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
from openmarkets.core.cache import _GLOBAL_CACHE
from openmarkets.core.catalog import ServerCatalog, resolve_catalog
from openmarkets.core.config import Settings, get_settings, parse_request_state_keys
from openmarkets.core.dependencies import MissingProviderDependencyError
from openmarkets.core.mcp_compat import ToolConfigurationError, configure_tool_arguments, registered_tools
from openmarkets.core.registry import DISABLE_PLUGINS_ENV, RegisteredService, get_registry, load_target
from openmarkets.core.research_context import register_research_context
from openmarkets.core.runtime import ProviderRuntime
from openmarkets.core.sources import open_source
from openmarkets.services.adapter import ServiceAdapter
from openmarkets.services.utils import is_tool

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


class _UnusablePluginError(Exception):
    """A third-party provider passed manifest validation but cannot be loaded."""

    def __init__(self, provider: str, reason: str):
        super().__init__(f"Provider '{provider}' cannot be loaded: {reason}")
        self.provider = provider
        self.reason = reason


def _prepare_service(registered: RegisteredService, runtime: ProviderRuntime | None) -> Any:
    """Import and construct one service, checking it against its manifest.

    A service bound to another runtime, or to none, would choose sources from
    the whole installation instead of from this server's enabled providers.
    """
    contribution = registered.contribution
    service_type = load_target(contribution.target)
    marked = {name for name in dir(service_type) if is_tool(getattr(service_type, name, None))}
    if marked != set(contribution.tools):
        raise ValueError(
            f"Unknown tools in {contribution.module}: {contribution.target} publishes "
            f"{', '.join(sorted(marked ^ set(contribution.tools)))} differently from its manifest"
        )
    if not (isinstance(service_type, type) and issubclass(service_type, ServiceAdapter)):
        raise TypeError(f"{contribution.target} must derive from ServiceAdapter, which holds its runtime")
    service = service_type(runtime=runtime)
    if service.runtime is not runtime:
        raise ValueError(f"{contribution.target} did not keep the runtime it was constructed with")
    return service


def _raise_if_third_party_failure(
    catalog: ServerCatalog, owner: str | None, subject: str, failure: BaseException
) -> None:
    """Raise _UnusablePluginError if a third-party provider owns what failed; otherwise return."""
    if owner in catalog.registry.third_party:
        raise _UnusablePluginError(str(owner), f"{subject}: {type(failure).__name__}: {failure}") from failure


def _register_catalog(tool_registrar: MCPServer, catalog: ServerCatalog, runtime: ProviderRuntime | None) -> None:
    """Publish exactly the catalog's tools, under exactly the catalog's names.

    Every service is imported, checked against its manifest, and constructed
    before anything is published. After each service registers, the published
    tools are compared with the catalog so far, so a tool can neither be
    dropped, added, nor answered by another implementation, and the service
    that caused a difference is known. A failure in a third-party provider's
    service, source, or tool at any of these steps raises _UnusablePluginError;
    any other failure is a registration error.
    """
    prepared = []
    for registered, names in catalog.services:
        try:
            service = _prepare_service(registered, runtime)
        except (Exception, SystemExit) as exc:
            _raise_if_third_party_failure(catalog, registered.owner, registered.contribution.target, exc)
            raise
        prepared.append((registered, service, names))
    # A third-party source serves built-in tools, so it must load as well.
    for provider in sorted(catalog.required & catalog.registry.third_party):
        for port in catalog.registry.ports:
            if provider not in catalog.port_sources(port):
                continue
            try:
                open_source(port, provider, runtime=runtime)
            except (Exception, SystemExit) as exc:
                _raise_if_third_party_failure(catalog, provider, f"{port} source", exc)
                raise
    expected: dict[str, Any] = {}
    for registered, service, names in prepared:
        try:
            service.register_tool_methods(tool_registrar, include=names)
            expected.update({name: getattr(service, name) for name in names})
            published = registered_tools(tool_registrar)
            if published is not None:
                differing = published.keys() ^ expected.keys() | {
                    name for name, method in expected.items() if published.get(name) != method
                }
                if differing:
                    raise RuntimeError(
                        f"Published tools differ from the resolved catalog: {', '.join(sorted(differing))}"
                    )
        except (Exception, SystemExit) as exc:
            _raise_if_third_party_failure(catalog, registered.owner, registered.contribution.target, exc)
            raise
    try:
        configure_tool_arguments(tool_registrar, catalog.source_choices)
    except ToolConfigurationError as exc:
        published_tool = catalog.tools.get(exc.tool_name)
        if published_tool is not None:
            _raise_if_third_party_failure(catalog, published_tool.service.owner, f"tool {exc.tool_name}", exc)
        raise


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


def _create_server(configuration: Settings, catalog: ServerCatalog) -> CORSMCPServer:
    """Create a new MCP server instance bound to one resolved catalog.

    Args:
        configuration: Application configuration settings.
        catalog: The tool surface this server publishes.

    Returns:
        MCPServer: New server instance.
    """
    request_state_keys = parse_request_state_keys(configuration.request_state_keys)
    request_state_security = (
        RequestStateSecurity(keys=request_state_keys, audience=configuration.name) if request_state_keys else None
    )
    runtime = ProviderRuntime(configuration.timeout, catalog=catalog)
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


def _log_providers(catalog: ServerCatalog) -> None:
    """Tell the operator which providers were left out and which third-party plugins are in use.

    This belongs to server creation, not to the registry, which is built once
    per process and does not know what a server selected.
    """
    if catalog.skipped:
        logger.warning("Some providers are not available. %s", catalog.skipped)
    registry = catalog.registry
    for provider in sorted(registry.third_party & catalog.enabled):
        distribution = registry.distributions.get(provider, "an unknown distribution")
        logger.info("Loaded third-party provider plugin '%s' from %s", provider, distribution)


def create_mcp(config: Settings | None = None) -> CORSMCPServer:
    """Create and configure the MCP server with registered tool methods.

    The catalog is resolved once and shared by the runtime, tool registration,
    and the provider reference. Resolution checks the dependencies of every
    named provider, before any service is imported. With ``providers="all"`` a
    third-party provider that cannot be loaded or registered is logged and left
    out, and the catalog is resolved again without it; a provider named
    explicitly must load.

    Args:
        config: Application configuration settings. Uses default if None.

    Returns:
        MCPServer: Configured MCP server instance.

    Raises:
        MissingProviderDependencyError: If a named provider's dependency is absent.
        RuntimeError: If tool registration fails.
    """
    configuration = config if config is not None else get_settings()
    registry = get_registry()
    excluded: dict[str, str] = {}
    while True:
        try:
            catalog = resolve_catalog(
                configuration.profile, configuration.modules, configuration.providers, registry, excluded=excluded
            )
        except ValueError as exception:
            if not excluded:
                raise
            # Nothing is left to publish once the unusable plugins logged above are left out.
            raise RuntimeError("Tool registration failed. See logs for details.") from exception
        server = _create_server(configuration, catalog)
        try:
            _register_catalog(server, catalog, server.provider_runtime)
            register_research_context(server, catalog)
        except _UnusablePluginError as failure:
            server.close()
            if catalog.explicit:
                logger.exception("Failed to register tools for profile '%s'.", catalog.profile)
                raise RuntimeError("Tool registration failed. See logs for details.") from failure
            # Each pass excludes one more provider, so this terminates.
            excluded[failure.provider] = failure.reason
            logger.error(
                "Left out provider plugin '%s': %s. Uninstall it or set %s=1.",
                failure.provider,
                failure.reason,
                DISABLE_PLUGINS_ENV,
            )
            continue
        except MissingProviderDependencyError:
            server.close()
            raise
        except BaseException as exception:
            server.close()
            if not isinstance(exception, Exception):
                raise
            logger.exception("Failed to register tools for profile '%s'.", catalog.profile)
            raise RuntimeError("Tool registration failed. See logs for details.") from exception
        _log_providers(catalog)
        logger.info(
            "Tool registration completed for modules %s and providers %s.", catalog.modules, sorted(catalog.required)
        )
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
