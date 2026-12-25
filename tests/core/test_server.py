import os
import subprocess
import sys
from unittest import mock

import pytest

import openmarkets.core.server as server
from openmarkets.core.config import Settings


@pytest.fixture
def stub_startup(monkeypatch):
    """Stub settings and server construction for main() tests.

    Returns a callable that installs a Settings mock with the given
    transport and yields the dict recording which runner was invoked.
    """

    def _install(transport: str) -> dict[str, bool]:
        monkeypatch.setattr(
            server,
            "get_settings",
            mock.Mock(return_value=mock.Mock(transport=transport, export_schema=None, debug=False)),
        )
        monkeypatch.setattr(server, "create_mcp", mock.Mock(return_value=mock.Mock()))

        called: dict[str, bool] = {}
        monkeypatch.setattr(server, "run_stdio_server", lambda mcp: called.setdefault("stdio", True))
        monkeypatch.setattr(server, "run_http_server", lambda mcp, settings: called.setdefault("http", True))
        return called

    return _install


@pytest.mark.parametrize("transport", ["stdio", "http"])
def test_main_selects_transport(stub_startup, transport):
    called = stub_startup(transport)

    server.main()

    assert called.get(transport)
    other = "http" if transport == "stdio" else "stdio"
    assert not called.get(other)


def test_main_invalid(monkeypatch, stub_startup):
    stub_startup("invalid")
    monkeypatch.setattr(server, "logger", mock.Mock())

    with pytest.raises(SystemExit) as excinfo:
        server.main()

    assert excinfo.value.code == 2


@pytest.mark.parametrize("arguments", [["--providers", "yahoo"], ["--profile", "sec", "--providers", "sec,yahoo"]])
def test_main_reports_a_named_providers_missing_dependency_without_a_traceback(monkeypatch, caplog, arguments):
    """The selection is refused while settings are validated, before logging is configured."""
    from importlib.util import find_spec

    monkeypatch.setattr(
        "openmarkets.core.dependencies.find_spec", lambda name: None if name == "yfinance" else find_spec(name)
    )
    monkeypatch.setattr("sys.argv", ["openmarkets", *arguments])
    with caplog.at_level("ERROR", logger="openmarkets.core.server"), pytest.raises(SystemExit) as excinfo:
        server.main()
    assert excinfo.value.code == 2
    assert "Missing provider dependencies (yahoo: yfinance). Install with: pip install openmarkets." in caplog.text


def test_run_stdio_server_exception(monkeypatch):
    mcp = mock.Mock()
    mcp.run.side_effect = RuntimeError("fail")
    monkeypatch.setattr(server, "logger", mock.Mock())

    with pytest.raises(RuntimeError):
        server.run_stdio_server(mcp)


def test_run_http_server_delegates_to_sdk():
    """Transport configuration is passed to the SDK runner, not to uvicorn."""
    mcp = mock.Mock()
    settings = Settings(port=9999)

    server.run_http_server(mcp, settings)

    kwargs = mcp.run.call_args.kwargs
    assert kwargs["transport"] == "streamable-http"
    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 9999
    assert kwargs["transport_security"].enable_dns_rebinding_protection is True
    assert kwargs["transport_security"].allowed_hosts == ["127.0.0.1:*", "localhost:*"]
    assert kwargs["transport_security"].allowed_origins == ["http://127.0.0.1:*", "http://localhost:*"]
    assert kwargs["stateless_http"] is False


def test_run_http_server_preserves_explicit_transport_configuration():
    mcp = mock.Mock()
    settings = Settings(
        host="127.0.0.1",
        port=9999,
        dns_rebinding_protection_enabled=False,
        http_allowed_hosts="mcp.example.com, proxy.example.com",
        cors_allow_origins="https://app.example.com/, https://research.example.com",
        http_stateless=True,
    )

    server.run_http_server(mcp, settings)

    assert mcp.run.call_args.kwargs["stateless_http"] is True
    security = mcp.run.call_args.kwargs["transport_security"]
    assert security.enable_dns_rebinding_protection is False
    assert security.allowed_hosts == ["mcp.example.com", "proxy.example.com"]
    assert security.allowed_origins == ["https://app.example.com", "https://research.example.com"]


def test_run_http_server_keyboard(monkeypatch):
    """Verifies the except KeyboardInterrupt branch as written.

    This is not the real SIGINT/SIGTERM path: verified against a running
    server that uvicorn.Server installs its own signal handlers and exits
    via sys.exit() directly, never letting KeyboardInterrupt propagate to
    this function. This test only proves the branch behaves correctly if
    something upstream of uvicorn (our own code, or a future SDK change)
    ever raises KeyboardInterrupt directly.
    """
    mcp = mock.Mock()
    mcp.run.side_effect = KeyboardInterrupt()
    logger_mock = mock.Mock()
    monkeypatch.setattr(server, "logger", logger_mock)

    with pytest.raises(SystemExit) as excinfo:
        server.run_http_server(
            mcp,
            Settings(),
        )

    assert excinfo.value.code == 0
    assert logger_mock.info.called


def test_run_http_server_exception(monkeypatch):
    mcp = mock.Mock()
    mcp.run.side_effect = Exception()
    logger_mock = mock.Mock()
    monkeypatch.setattr(server, "logger", logger_mock)

    with pytest.raises(SystemExit) as excinfo:
        server.run_http_server(
            mcp,
            Settings(),
        )

    assert excinfo.value.code == 1
    assert logger_mock.exception.called


def test_main_exports_schema(monkeypatch, tmp_path):
    out_file = tmp_path / "schema.json"
    fake_settings = mock.Mock(export_schema=str(out_file), transport="stdio")
    monkeypatch.setattr(server, "get_settings", mock.Mock(return_value=fake_settings))
    monkeypatch.setattr(server, "create_mcp", mock.Mock(return_value=mock.Mock()))
    monkeypatch.setattr(server, "export_schema", mock.Mock(return_value=[{"name": "test_tool"}]))

    with pytest.raises(SystemExit) as excinfo:
        server.main()
    assert excinfo.value.code == 0
    assert out_file.exists()
    assert "test_tool" in out_file.read_text()


def test_main_exports_schema_stdout(monkeypatch, capsys):
    fake_settings = mock.Mock(export_schema="-", transport="stdio")
    monkeypatch.setattr(server, "get_settings", mock.Mock(return_value=fake_settings))
    monkeypatch.setattr(server, "create_mcp", mock.Mock(return_value=mock.Mock()))
    monkeypatch.setattr(server, "export_schema", mock.Mock(return_value=[{"name": "test_tool"}]))

    with pytest.raises(SystemExit) as excinfo:
        server.main()
    assert excinfo.value.code == 0
    captured = capsys.readouterr()
    assert "test_tool" in captured.out


@pytest.mark.parametrize("outcome", ["return", "error", "exit", "export", "export-error"])
def test_main_releases_owned_resources_on_every_exit(monkeypatch, outcome):
    settings = Settings(profile="sec", export_schema="-" if outcome.startswith("export") else None)
    transport = mock.Mock()
    mcp = server.create_mcp(settings)
    monkeypatch.setattr("curl_cffi.requests.Session", mock.Mock(return_value=transport))
    runtime = mcp.provider_runtime
    # Activate real runtime ownership so the test detects an actual resource
    # leak, rather than merely checking whether a close method was called.
    assert runtime.session is transport
    runtime.cache.set("owned-result", {"value": 1})
    assert runtime.execution.gather({"work": lambda: 1}) == {"work": 1}
    monkeypatch.setattr(server, "get_settings", lambda *args: settings)
    monkeypatch.setattr(server, "create_mcp", lambda *args: mcp)
    failure = RuntimeError("transport or export failed")
    runner = mock.Mock(side_effect={"error": failure, "exit": SystemExit(9)}.get(outcome))
    monkeypatch.setattr(server, "run_stdio_server", runner)
    if outcome == "export-error":
        monkeypatch.setattr(server, "export_schema", mock.Mock(side_effect=failure))

    try:
        if outcome in {"error", "export-error"}:
            with pytest.raises(RuntimeError) as error:
                server.main()
            assert error.value is failure
        elif outcome in {"exit", "export"}:
            with pytest.raises(SystemExit) as error:
                server.main()
            assert error.value.code == (9 if outcome == "exit" else 0)
        else:
            server.main()

        transport.close.assert_called_once()
        assert len(runtime.cache) == 0
        with pytest.raises(RuntimeError, match="closed"):
            _ = runtime.session
        with pytest.raises(RuntimeError, match="closed"):
            runtime.execution.gather({"work": lambda: 1})
    finally:
        mcp.close()


@pytest.mark.parametrize(("arguments", "level"), [([], "INFO"), (["--debug"], "DEBUG")])
def test_a_plugin_that_logs_while_loading_does_not_silence_the_server(tmp_path, arguments, level):
    """Logging through the root logger configures it, unless the server has done so first."""
    metadata = tmp_path / "noisy-1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Metadata-Version: 2.1\nName: openmarkets-noisy\nVersion: 1.0\n")
    (metadata / "entry_points.txt").write_text("[openmarkets.providers]\nnoisy = noisy_plugin:plugin\n")
    (tmp_path / "noisy_plugin.py").write_text(
        "import logging\nlogging.warning('beta')\n"
        "from openmarkets.plugin import ProviderPlugin\n"
        "plugin = ProviderPlugin(name='noisy', description='Logs on import')\n"
    )
    script = """
import atexit, logging, sys
atexit.register(lambda: print("root level", logging.getLevelName(logging.getLogger().level), file=sys.stderr))
from openmarkets.core.server import main
main()
"""
    environment = {name: value for name, value in os.environ.items() if not name.startswith("OPENMARKETS_")}
    paths = [str(tmp_path), *filter(None, [environment.get("PYTHONPATH")])]
    result = subprocess.run(
        [sys.executable, "-c", script, "--profile", "sec", "--export-schema", str(tmp_path / "tools.json"), *arguments],
        cwd=tmp_path,
        env={**environment, "PYTHONPATH": os.pathsep.join(paths)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "Loaded third-party provider plugin 'noisy' from openmarkets-noisy" in result.stderr
    assert f"root level {level}" in result.stderr
