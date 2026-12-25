import re
from pathlib import Path
from unittest import mock

import pytest
from mcp import Client

import openmarkets
import openmarkets.core.mcpserver as mcpserver
import openmarkets.services
from openmarkets.core.registry import get_registry, load_target
from openmarkets.core.runtime import ProviderRuntime

_SERVICE_NAMES = [
    "AnalysisService",
    "CommoditiesService",
    "CryptoService",
    "FertilizerService",
    "FinancialsService",
    "FixedIncomeService",
    "ForexService",
    "FundsService",
    "HoldingsService",
    "MacroeconomicsService",
    "MarketIndexService",
    "MarketsService",
    "OptionsService",
    "PortfolioService",
    "PriceHistoryService",
    "ScreenerService",
    "SECService",
    "SectorIndustryService",
    "StockService",
    "TechnicalAnalysisService",
]


def test_server_instructions_are_concise_and_research_specific():
    assert len(mcpserver.INSTRUCTIONS) <= 512
    assert "missing data rather than zero" in mcpserver.INSTRUCTIONS
    assert "personalized investment advice" in mcpserver.INSTRUCTIONS


def _stub_all_services(monkeypatch, *, failing: str | None = None) -> None:
    """Replace every service's register_tool_methods with a mock.

    Args:
        monkeypatch: pytest monkeypatch fixture.
        failing: Name of a service whose registration should raise.
    """
    for name in _SERVICE_NAMES:
        side_effect = Exception("fail") if name == failing else None
        monkeypatch.setattr(
            getattr(openmarkets.services, name),
            "register_tool_methods",
            mock.Mock(side_effect=side_effect),
        )


@pytest.mark.parametrize(
    ("wrapper_method", "base_method"),
    [
        ("streamable_http_app", "streamable_http_app"),
        ("sse_app", "sse_app"),
    ],
)
def test_cors_wrapped_apps_add_cors_middleware(monkeypatch, make_middleware_spy_app, wrapper_method, base_method):
    monkeypatch.setattr(
        mcpserver.MCPServer,
        base_method,
        lambda self, **kwargs: make_middleware_spy_app(),
    )

    mcp = mcpserver.CORSMCPServer()
    app = getattr(mcp, wrapper_method)()
    assert app.middleware_calls


def test_cors_middleware_uses_configured_origins(monkeypatch, make_middleware_spy_app):
    """Allowed origins are taken from the injected value, not a global lookup."""
    monkeypatch.setattr(
        mcpserver.MCPServer,
        "streamable_http_app",
        lambda self, **kwargs: make_middleware_spy_app(),
    )

    mcp = mcpserver.CORSMCPServer(allow_origins=["https://example.com"])
    app = mcp.streamable_http_app()

    _, kwargs = app.middleware_calls[0]
    assert kwargs["allow_origins"] == ["https://example.com"]


def test_cors_middleware_defaults_to_wildcard(monkeypatch, make_middleware_spy_app):
    monkeypatch.setattr(
        mcpserver.MCPServer,
        "streamable_http_app",
        lambda self, **kwargs: make_middleware_spy_app(),
    )

    app = mcpserver.CORSMCPServer().streamable_http_app()

    _, kwargs = app.middleware_calls[0]
    assert kwargs["allow_origins"] == ["*"]


def test_create_mcp_registers_all(monkeypatch):
    config = mcpserver.Settings(cors_allow_origins="*")
    config.timeout = 5.0
    mcp_instance = mock.Mock()
    monkeypatch.setattr(mcpserver, "CORSMCPServer", mock.Mock(return_value=mcp_instance))
    monkeypatch.setattr(mcpserver, "get_settings", mock.Mock(return_value=config))
    _stub_all_services(monkeypatch)

    mcp = mcpserver.create_mcp(config)

    assert mcp is mcp_instance


def test_create_mcp_passes_configured_origins(monkeypatch):
    """The factory forwards settings-derived origins to the server."""
    config = mcpserver.Settings()
    config.name = "Test Server"
    config.cors_allow_origins = "https://a.example,https://b.example"
    config.timeout = 5.0
    server_factory = mock.Mock(return_value=mock.Mock())
    monkeypatch.setattr(mcpserver, "CORSMCPServer", server_factory)
    _stub_all_services(monkeypatch)

    mcpserver.create_mcp(config)

    assert server_factory.call_args.kwargs["allow_origins"] == [
        "https://a.example",
        "https://b.example",
    ]


def test_create_mcp_configures_request_state_key_ring():
    key_ring = "a" * 32 + "," + "b" * 32
    server = mcpserver.create_mcp(mcpserver.Settings(profile="minimal", request_state_keys=key_ring))

    boundaries = [item for item in server._lowlevel_server.middleware if type(item).__name__ == "RequestStateBoundary"]
    assert len(boundaries) == 1
    boundary = boundaries[0]
    assert boundary._audience == "Open Markets Server"
    assert len(boundary._security.codec._ring) == 2


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("*", ["*"]),
        ("https://a.example,https://b.example", ["https://a.example", "https://b.example"]),
        ("https://a.example, https://b.example", ["https://a.example", "https://b.example"]),
        ("https://a.example,", ["https://a.example"]),
        ("", []),
        (" , ", []),
        # A trailing slash is always a typo: an Origin header never carries a
        # path (RFC 6454), so "https://a.example/" would otherwise never
        # match a real browser's Origin header.
        ("https://a.example/", ["https://a.example"]),
        ("https://a.example/, https://b.example/", ["https://a.example", "https://b.example"]),
        # Duplicates collapse rather than being passed through verbatim.
        ("https://a.example,https://a.example", ["https://a.example"]),
    ],
)
def test_parse_allowed_origins_trims_and_drops_empty(raw, expected):
    """Whitespace, trailing slashes and duplicates must not produce
    origins that silently fail to match a real Origin header."""
    assert mcpserver._parse_allowed_origins(raw) == expected


def test_parse_allowed_origins_preserves_first_occurrence_order():
    """Deduplication must not reorder distinct origins."""
    assert mcpserver._parse_allowed_origins("https://c.example,https://a.example,https://c.example") == [
        "https://c.example",
        "https://a.example",
    ]


def test_create_mcp_uses_get_settings_when_not_provided(monkeypatch):
    mcp_instance = mock.Mock()
    monkeypatch.setattr(mcpserver, "CORSMCPServer", mock.Mock(return_value=mcp_instance))
    get_settings_mock = mock.Mock(return_value=mcpserver.Settings(cors_allow_origins="*", timeout=5.0))
    monkeypatch.setattr(mcpserver, "get_settings", get_settings_mock)
    _stub_all_services(monkeypatch)

    mcp = mcpserver.create_mcp()

    get_settings_mock.assert_called_once()
    assert mcp is mcp_instance


def test_create_mcp_register_exception(monkeypatch):
    config = mcpserver.Settings(cors_allow_origins="*")
    config.timeout = 5.0
    mcp_instance = mock.Mock()
    monkeypatch.setattr(mcpserver, "CORSMCPServer", mock.Mock(return_value=mcp_instance))
    monkeypatch.setattr(mcpserver, "get_settings", mock.Mock(return_value=config))
    _stub_all_services(monkeypatch, failing="AnalysisService")
    monkeypatch.setattr(mcpserver, "logger", mock.Mock())

    with pytest.raises(RuntimeError):
        mcpserver.create_mcp(config)


@pytest.mark.parametrize("failure", [RuntimeError("SDK construction failed"), KeyboardInterrupt()])
def test_sdk_constructor_failure_releases_allocated_runtime(monkeypatch, failure):
    runtime = ProviderRuntime()
    monkeypatch.setattr(mcpserver, "ProviderRuntime", mock.Mock(return_value=runtime))
    monkeypatch.setattr(mcpserver.MCPServer, "__init__", mock.Mock(side_effect=failure))
    try:
        with pytest.raises(type(failure)) as error:
            mcpserver.create_mcp(mcpserver.Settings(profile="sec"))
        assert error.value is failure
        with pytest.raises(RuntimeError, match="closed"):
            _ = runtime.session
        with pytest.raises(RuntimeError, match="closed"):
            runtime.execution.gather({"work": lambda: 1})
    finally:
        runtime.close()


def test_published_tool_surface_is_explicit():
    """Every service tool is opt-in and the surface is stable.

    Guards against both a regression to reflection-based publication and an
    accidental change in the number of exposed tools.
    """
    import openmarkets.services as services

    published = {name: getattr(services, name)().tool_names() for name in services.__all__}

    assert sum(len(names) for names in published.values()) == 125
    for names in published.values():
        assert names, "every service must publish at least one tool"
        assert all(
            name.startswith(("get_", "list_", "search_", "compare_", "calculate_", "backtest_")) for name in names
        )


@pytest.mark.asyncio
async def test_published_tools_have_directory_quality_metadata():
    """Keep every tool within Anthropic's directory metadata constraints."""
    tools = await mcpserver.create_mcp(mcpserver.Settings(profile="full")).list_tools()

    assert len(tools) == 125
    for published_tool in tools:
        assert len(published_tool.name) <= 64
        assert published_tool.title
        assert published_tool.description
        assert len(published_tool.description) <= 500
        assert published_tool.description.startswith("Use this tool to ")
        assert "Args:" not in published_tool.description
        assert "Returns:" not in published_tool.description
        assert published_tool.input_schema["additionalProperties"] is False
        assert published_tool.annotations is not None
        assert published_tool.annotations.title == published_tool.title
        assert published_tool.annotations.read_only_hint is True
        assert published_tool.annotations.destructive_hint is False


def test_readme_tool_catalog_matches_published_surface():
    """Keep the public tool catalog aligned with runtime registration.

    A correct grand total is insufficient: additions and removals in different
    services can cancel out while leaving clients with nonexistent tool names.
    """
    readme = Path(__file__).parents[2] / "README.md"
    catalog = readme.read_text(encoding="utf-8").split("## 🛠️ Complete Directory", 1)[1].split("\n---", 1)[0]
    sections = re.finditer(
        r"^### \d+\. .*?\(`(?P<class>\w+)` — (?P<count>\d+) tools?\)\n"
        r"(?P<body>.*?)(?=^### \d+\.|\Z)",
        catalog,
        flags=re.MULTILINE | re.DOTALL,
    )
    documented = {
        match["class"]: (
            int(match["count"]),
            set(re.findall(r"^- `([A-Za-z0-9_]+)\(", match["body"], flags=re.MULTILINE)),
        )
        for match in sections
    }
    published = {
        service.__name__: set(service().tool_names())
        for service in (load_target(item.contribution.target) for item in get_registry().services)
    }

    assert set(documented) == set(published)
    for service_class, tool_names in published.items():
        documented_count, documented_names = documented[service_class]
        assert documented_count == len(tool_names), service_class
        assert documented_names == tool_names, service_class


def test_export_schema():
    tool_mock = mock.Mock()
    tool_mock.model_dump.return_value = {"name": "sample_tool", "description": "sample"}

    server_mock = mock.AsyncMock()
    server_mock.list_tools.return_value = [tool_mock]

    result = mcpserver.export_schema(server_mock)
    assert result == [{"name": "sample_tool", "description": "sample"}]


@pytest.mark.asyncio
async def test_export_schema_requires_async_variant_inside_event_loop():
    with pytest.raises(RuntimeError, match="export_schema_async"):
        mcpserver.export_schema(mock.AsyncMock())


@pytest.mark.asyncio
async def test_v2_client_negotiates_in_memory_and_receives_server_metadata():
    """Exercise the v2 Client path without a network or subprocess.

    The raw stdio/HTTP tests cover wire framing; this specifically guards the
    new v2 dispatcher, protocol negotiation, server identity, and cache hints.
    """
    server = mcpserver.create_mcp(mcpserver.Settings(profile="minimal"))

    async with Client(server) as client:
        assert client.protocol_version == "2026-07-28"
        assert client.server_info is not None
        assert client.server_info.version == openmarkets.__version__
        assert client.server_info.website_url == "https://openmarkets.dev"
        assert client.server_capabilities.tools is not None
        tools = await client.list_tools()
        assert tools.ttl_ms == 60_000
        assert tools.cache_scope == "public"

    assert server._lowlevel_server.cache_hints["tools/list"].ttl_ms == 60_000


@pytest.mark.asyncio
async def test_tools_reject_unknown_arguments_and_advertise_strict_schema():
    server = mcpserver.create_mcp(mcpserver.Settings(profile="crypto"))
    schemas = await server.list_tools()
    tool_schema = next(tool for tool in schemas if tool.name == "get_crypto_info")
    assert tool_schema.title == "Get Crypto Info"
    assert tool_schema.annotations is not None
    assert tool_schema.annotations.title == "Get Crypto Info"
    assert tool_schema.input_schema["additionalProperties"] is False

    with pytest.raises(Exception, match="Extra inputs are not permitted"):
        await server.call_tool("get_crypto_info", {"ticker": "BTC", "bogus": True})


@pytest.mark.parametrize(
    "profile",
    [
        "full",
        "minimal",
        "equities",
        "quant",
        "macro",
        "commodities",
        "forex",
        "crypto",
        "fixed_income",
        "macroeconomics",
        "sec",
        "portfolio",
    ],
)
def test_create_mcp_profiles(profile):
    config = mcpserver.Settings(profile=profile)

    server = mcpserver.create_mcp(config)

    assert server is not None


def test_bearer_auth_middleware():
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    async def homepage(request):
        return PlainTextResponse("ok")

    async def health(request):
        return PlainTextResponse("healthy")

    app = Starlette(routes=[Route("/", homepage, methods=["GET", "OPTIONS"]), Route("/health", health)])
    app.add_middleware(mcpserver.BearerAuthMiddleware, secret="my-secret-token")

    client = TestClient(app)

    # Health check is excluded
    resp_health = client.get("/health")
    assert resp_health.status_code == 200

    # OPTIONS preflight is excluded
    resp_options = client.options("/")
    assert resp_options.status_code == 200

    # Missing auth returns 401
    resp_unauth = client.get("/")
    assert resp_unauth.status_code == 401
    assert "Unauthorized" in resp_unauth.text

    # Invalid token returns 401
    resp_bad = client.get("/", headers={"Authorization": "Bearer wrong-token"})
    assert resp_bad.status_code == 401

    # Valid token returns 200
    resp_good = client.get("/", headers={"Authorization": "Bearer my-secret-token"})
    assert resp_good.status_code == 200
    assert resp_good.text == "ok"


def test_cors_mcpserver_streamable_http_routes():
    from starlette.testclient import TestClient

    mcp = mcpserver.CORSMCPServer()
    app = mcp.streamable_http_app()
    client = TestClient(app)

    # /health probe returns healthy
    resp_health = client.get("/health")
    assert resp_health.status_code == 200
    assert resp_health.text == "healthy"

    # /metrics endpoint returns Prometheus text format
    resp_metrics = client.get("/metrics")
    assert resp_metrics.status_code == 200
    assert "openmarkets_uptime_seconds" in resp_metrics.text
    assert "openmarkets_cache_entries" in resp_metrics.text

    challenge = client.get("/.well-known/openai-apps-challenge")
    assert challenge.status_code == 404


def test_openai_apps_challenge_returns_exact_token_without_authentication():
    from starlette.testclient import TestClient

    token = "openai-verification-token"
    mcp = mcpserver.CORSMCPServer(
        auth_enabled=True,
        auth_secret="mcp-secret",
        openai_apps_challenge_token=token,
    )
    client = TestClient(mcp.streamable_http_app())

    response = client.get("/.well-known/openai-apps-challenge")

    assert response.status_code == 200
    assert response.text == token
    assert response.headers["content-type"].startswith("text/plain")
