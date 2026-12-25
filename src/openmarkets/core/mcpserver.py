"""MCP server factory and CORS-enabled server class.

Provides the server class used by Open Markets and a factory that
registers the selected workflow tools against the official MCP Python SDK
(v2), where the former ``FastMCP`` class is named ``MCPServer``.
"""

import asyncio
import hmac
import inspect
import logging
import time
from contextlib import asynccontextmanager
from typing import Any

from mcp.server import MCPServer
from mcp.server.caching import CacheHint
from mcp.server.request_state import RequestStateSecurity
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from openmarkets import __version__
from openmarkets.core.assetfeed import API_KEY_ENV, assetfeed_api_key
from openmarkets.core.cache import _GLOBAL_CACHE
from openmarkets.core.config import Settings, get_settings, parse_request_state_keys
from openmarkets.core.dependencies import MissingProviderDependencyError, require_providers
from openmarkets.core.mcp_compat import configure_tool_arguments
from openmarkets.core.profiles import (
    DEFAULT_PROFILE,
    TOOL_CAPABILITIES,
    load_service,
    select_surface,
    selected_providers,
    tool_sources,
)
from openmarkets.core.research_context import register_research_context
from openmarkets.core.runtime import ProviderRuntime

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Use Open Markets for public financial research and quantitative analysis. "
    "Resolve ticker and date inputs before requesting detailed datasets. Prefer curated or summary tools first, "
    "then fetch full statements, histories, filings, or option chains only when needed. Treat provider absence as "
    "missing data rather than zero. Cite returned source URLs when available and state timestamps, currencies, "
    "periods, and material data limitations. Do not present outputs as personalized investment advice."
)
_TOOLS_LIST_CACHE_HINT = CacheHint(ttl_ms=60_000, scope="public")

_SERVER_START_TIME = time.monotonic()


async def _health_endpoint(request: Request) -> Response:
    return PlainTextResponse("healthy")


async def _metrics_endpoint(request: Request) -> Response:
    runtime = getattr(request.app.state, "provider_runtime", None)
    uptime = time.monotonic() - (runtime.started_at if isinstance(runtime, ProviderRuntime) else _SERVER_START_TIME)
    cache_size = len(runtime.cache if isinstance(runtime, ProviderRuntime) else _GLOBAL_CACHE)
    content = (
        f"# HELP openmarkets_uptime_seconds Total server uptime in seconds\n"
        f"# TYPE openmarkets_uptime_seconds gauge\n"
        f"openmarkets_uptime_seconds {uptime:.2f}\n"
        f"# HELP openmarkets_cache_entries Total active cache entries\n"
        f"# TYPE openmarkets_cache_entries gauge\n"
        f"openmarkets_cache_entries {cache_size}\n"
    )
    return PlainTextResponse(content, media_type="text/plain; version=0.0.4")


async def _openai_apps_challenge_endpoint(request: Request) -> Response:
    """Return the exact token used to verify control of the MCP host."""
    token = getattr(request.app.state, "openai_apps_challenge_token", "")
    if not isinstance(token, str) or not token:
        return PlainTextResponse("Not configured", status_code=404)
    return PlainTextResponse(token)


class BearerAuthMiddleware(BaseHTTPMiddleware):
    """Middleware enforcing Bearer token authentication on HTTP endpoints."""

    def __init__(self, app: Any, secret: str) -> None:
        super().__init__(app)
        self.secret = secret

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        public_paths = ("/health", "/metrics", "/.well-known/openai-apps-challenge")
        if request.method == "OPTIONS" or request.url.path in public_paths:
            return await call_next(request)

        auth_header = request.headers.get("Authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            return JSONResponse(
                status_code=401,
                content={"error": "Unauthorized", "message": "Missing or invalid Bearer token."},
            )

        token = auth_header.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(token, self.secret):
            return JSONResponse(
                status_code=401,
                content={"error": "Unauthorized", "message": "Invalid authentication token."},
            )

        return await call_next(request)


class CORSMCPServer(MCPServer):
    """MCP server that adds CORS and Bearer auth middleware to its HTTP applications."""

    def __init__(
        self,
        *args: Any,
        allow_origins: list[str] | None = None,
        auth_enabled: bool = False,
        auth_secret: str = "",
        openai_apps_challenge_token: str = "",
        provider_runtime: ProviderRuntime | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialise the server.

        Args:
            *args: Positional arguments forwarded to ``MCPServer``.
            allow_origins: Origins permitted by the CORS middleware.
                Defaults to ``["*"]`` when not supplied.
            auth_enabled: Whether HTTP Bearer authentication is enforced.
            auth_secret: Shared secret for Bearer token validation.
            openai_apps_challenge_token: Exact OpenAI domain-verification token.
            **kwargs: Keyword arguments forwarded to ``MCPServer``.
        """
        self.provider_runtime = provider_runtime
        if provider_runtime is not None:

            @asynccontextmanager
            async def lifespan(_server):
                try:
                    yield provider_runtime
                finally:
                    await asyncio.to_thread(provider_runtime.close)

            kwargs["lifespan"] = lifespan
        super().__init__(*args, **kwargs)
        self._allow_origins = allow_origins if allow_origins is not None else ["*"]
        self._auth_enabled = auth_enabled
        self._auth_secret = auth_secret
        self._openai_apps_challenge_token = openai_apps_challenge_token

    def close(self) -> None:
        """Release resources for direct users that do not enter a transport lifespan."""
        if self.provider_runtime is not None:
            self.provider_runtime.close()

    def streamable_http_app(self, **kwargs: Any) -> Starlette:
        """Return the StreamableHTTP application with auth, CORS, and metrics."""
        application = super().streamable_http_app(**kwargs)
        self._add_observability_routes(application)
        self._add_auth_middleware(application)
        self._add_cors_middleware(application)
        return application

    def sse_app(self, **kwargs: Any) -> Starlette:
        """Return the SSE application with auth, CORS, and metrics."""
        application = super().sse_app(**kwargs)
        self._add_observability_routes(application)
        self._add_auth_middleware(application)
        self._add_cors_middleware(application)
        return application

    def _add_observability_routes(self, application: Starlette) -> None:
        """Add public operational and domain-verification routes."""
        if hasattr(application, "routes"):
            application.state.openai_apps_challenge_token = self._openai_apps_challenge_token
            application.state.provider_runtime = self.provider_runtime
            application.routes.append(Route("/health", _health_endpoint, methods=["GET"]))
            application.routes.append(Route("/metrics", _metrics_endpoint, methods=["GET"]))
            application.routes.append(
                Route(
                    "/.well-known/openai-apps-challenge",
                    _openai_apps_challenge_endpoint,
                    methods=["GET"],
                )
            )

    def _add_auth_middleware(self, application: Starlette) -> None:
        """Add Bearer auth middleware if enabled."""
        if self._auth_enabled:
            if not self._auth_secret.strip():
                raise ValueError("HTTP authentication cannot be enabled without a non-empty secret")
            application.add_middleware(BearerAuthMiddleware, secret=self._auth_secret)

    def _add_cors_middleware(self, application: Starlette) -> None:
        """Add CORS middleware to a Starlette application.

        Args:
            application: The Starlette app to configure.
        """
        application.add_middleware(
            CORSMiddleware,
            allow_origins=self._allow_origins,
            allow_credentials="*" not in self._allow_origins,
            allow_methods=["*"],
            allow_headers=["*"],
        )


def _register_all_services(
    tool_registrar: MCPServer,
    profile: str = DEFAULT_PROFILE,
    *,
    modules: str = "",
    providers: str = "all",
    runtime: ProviderRuntime | None = None,
) -> dict[str, tuple[str, ...]]:
    """Load selected modules and publish only tools belonging to selected providers.

    Check provider dependencies before importing services, then validate all
    selected tool names before publication. Invalid configuration must not
    silently shrink the requested surface. Return the published tool names mapped
    to enabled providers in preference order.
    """
    selections = select_surface(profile, modules, providers)
    if not assetfeed_api_key():
        # AssetFeed is opt-in: without the user's own key its tools are not published.
        selections = tuple(selection for selection in selections if selection.name != "assetfeed")
        if not selections:
            raise ValueError(f"Set {API_KEY_ENV} to use the AssetFeed tools")
    required = {provider for selection in selections for provider in selection.providers}
    require_providers(required)
    try:
        prepared = []
        source_choices: dict[str, tuple[str, ...]] = {}
        published_sources: dict[str, tuple[str, ...]] = {}
        for selection in selections:
            service = load_service(selection.name)(runtime=runtime)
            declared = frozenset(service.tool_names())
            unknown = (selection.tools or frozenset()) - declared
            unknown_overrides = {
                name for name, capability in TOOL_CAPABILITIES.items() if capability.module == selection.name
            } - declared
            if unknown or unknown_overrides:
                raise ValueError(f"Unknown tools in {selection.name}: {', '.join(sorted(unknown | unknown_overrides))}")
            included = frozenset(
                name
                for name in declared
                if (selection.tools is None or name in selection.tools)
                and set(tool_sources(selection.name, name)) & selection.providers
            )
            if not included:
                raise ValueError(f"No tools selected from {selection.name}")
            for name in included:
                published_sources[name] = tuple(
                    source for source in tool_sources(selection.name, name) if source in selection.providers
                )
                if name in TOOL_CAPABILITIES and len(TOOL_CAPABILITIES[name].sources) > 1:
                    source_choices[name] = published_sources[name]
            prepared.append((service, included))
        for service, included in prepared:
            service.register_tool_methods(tool_registrar, include=included)
        configure_tool_arguments(tool_registrar, source_choices)
        logger.info(
            "Tool registration completed for modules %s and providers %s.",
            tuple(selection.name for selection in selections),
            sorted(required),
        )
        return published_sources
    except MissingProviderDependencyError:
        raise
    except Exception as exception:
        logger.exception("Failed to register tools for profile '%s'.", profile)
        raise RuntimeError("Tool registration failed. See logs for details.") from exception


def _parse_allowed_origins(cors_allow_origins: str) -> list[str]:
    """Parse a comma-separated origins string into a clean list.

    Tolerates the whitespace operators naturally add around commas
    (``"a, b"``) and trailing commas, and strips a trailing ``/`` - an
    Origin header never carries a path (RFC 6454), so a trailing slash in
    the configured value is always a typo, not a meaningful difference.
    Left uncorrected, any of these silently prevent that origin from ever
    matching a real browser's ``Origin`` header.

    Args:
        cors_allow_origins: Raw comma-separated origins setting.

    Returns:
        list[str]: Non-empty, normalised origins, in the order given with
        duplicates removed.
    """
    seen: dict[str, None] = {}
    for origin in cors_allow_origins.split(","):
        cleaned = origin.strip().rstrip("/")
        if cleaned:
            seen[cleaned] = None
    return list(seen)


def _create_server(configuration: Settings) -> CORSMCPServer:
    """Create a new MCP server instance.

    Args:
        configuration: Application configuration settings.

    Returns:
        MCPServer: New server instance.
    """
    request_state_keys = parse_request_state_keys(configuration.request_state_keys)
    request_state_security = (
        RequestStateSecurity(keys=request_state_keys, audience=configuration.name) if request_state_keys else None
    )
    runtime = ProviderRuntime(configuration.timeout, providers=selected_providers(configuration.providers))
    try:
        return CORSMCPServer(
            name=configuration.name,
            version=__version__,
            website_url="https://openmarkets.dev",
            instructions=INSTRUCTIONS,
            cache_hints={"tools/list": _TOOLS_LIST_CACHE_HINT},
            request_state_security=request_state_security,
            allow_origins=_parse_allowed_origins(configuration.cors_allow_origins),
            auth_enabled=configuration.http_auth_enabled,
            auth_secret=configuration.http_auth_secret,
            openai_apps_challenge_token=configuration.openai_apps_challenge_token,
            provider_runtime=runtime,
        )
    except BaseException:
        runtime.close()
        raise


def create_mcp(config: Settings | None = None) -> CORSMCPServer:
    """Create and configure the MCP server with registered tool methods.

    Args:
        config: Application configuration settings. Uses default if None.

    Returns:
        MCPServer: Configured MCP server instance.

    Raises:
        RuntimeError: If tool registration fails.
    """
    configuration = config if config is not None else get_settings()
    server = _create_server(configuration)
    try:
        published_sources = _register_all_services(
            server,
            profile=configuration.profile,
            modules=configuration.modules,
            providers=configuration.providers,
            runtime=server.provider_runtime,
        )
        register_research_context(server, published_sources)
    except BaseException:
        server.close()
        raise
    return server


async def export_schema_async(mcp_instance: MCPServer | None = None) -> list[dict]:
    """Export the JSON schema for all registered MCP tools.

    Args:
        mcp_instance: Optional MCPServer instance. If None, creates a default server.

    Returns:
        list[dict]: List of tool schema dictionaries.
    """
    server = mcp_instance or create_mcp()

    try:
        tools_res = server.list_tools()
        tools = await tools_res if inspect.isawaitable(tools_res) else tools_res
        if not isinstance(tools, (list, tuple)):
            raise RuntimeError("MCP tool listing returned an unexpected response")
        # The SDK types the list as a union; registered tools are Tool models.
        return [tool.model_dump(by_alias=True) if hasattr(tool, "model_dump") else tool for tool in tools]  # pyright: ignore[reportReturnType]
    finally:
        if mcp_instance is None and isinstance(server, CORSMCPServer):
            server.close()


def export_schema(mcp_instance: MCPServer | None = None) -> list[dict]:
    """Synchronously export tool schemas when no event loop is running.

    Async callers must use :func:`export_schema_async`; attempting to nest
    ``asyncio.run`` would leak a coroutine and fail with an opaque runtime
    error.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(export_schema_async(mcp_instance))
    raise RuntimeError("export_schema() cannot run inside an event loop; use 'await export_schema_async()'")
