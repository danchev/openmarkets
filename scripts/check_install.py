"""Install the plain wheel and exercise runtime selections in a clean environment.

Usage: python scripts/check_install.py dist/openmarkets-*.whl
Requires uv on PATH; the runner itself uses only the Python standard library.
Run from a checkout containing tests/fixtures/tool_providers.json, the independent
public tool ownership contract shared with the integration tests.
"""

import argparse
import ast
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile


@dataclass(frozen=True)
class RuntimeCase:
    name: str
    modules: tuple[str, ...] = ()
    providers: tuple[str, ...] = ()
    profile: str | None = None


def expected_tool_providers() -> dict[str, set[str]]:
    """Read an independently reviewed contract, never infer expected ownership."""
    fixture = Path(__file__).resolve().parents[1] / "tests/fixtures/tool_providers.json"
    providers = json.loads(fixture.read_text(encoding="utf-8"))
    expected = {}
    for provider, names in providers.items():
        assert names, f"Provider {provider} has no tools in the contract"
        for name in names:
            expected.setdefault(name, set()).add(provider)
    # Opt-in tools are outside the fixture, which lists the default catalog.
    expected.update({name: {"assetfeed"} for name in ("get_asset_mentions", "get_asset_sentiment")})
    return expected


def expected_profile_tools() -> dict[str, list[str]]:
    """Workflow contracts are independent of the wheel's profile definitions."""
    fixture = Path(__file__).resolve().parents[1] / "tests/fixtures/tool_profiles.json"
    profiles = json.loads(fixture.read_text(encoding="utf-8"))
    for alias, target in {"minimal": "overview", "equities": "research", "quant": "portfolio"}.items():
        profiles[alias] = profiles[target]
    return profiles


def verify_ownership(installed: dict, tools: dict[str, set[str]], expected: dict[str, set[str]]) -> None:
    """Reject catalog and declaration drift even when tool counts remain equal."""
    declared = [name for names in tools.values() for name in names]
    assert len(declared) == len(set(declared)), "Different modules publish duplicate tool names"
    assert set(declared) == set(expected), (
        f"Tool contract mismatch: missing={set(expected) - set(declared)}, unknown={set(declared) - set(expected)}"
    )
    assert set(installed["modules"]) == set(tools), "Catalog and declared modules differ"
    assert set(installed["capabilities"]) <= set(declared), "Capabilities name unknown tools"
    for module, names in tools.items():
        spec = installed["modules"][module]
        for name in names:
            capability = installed["capabilities"].get(name)
            if capability is not None:
                assert capability["module"] == module, f"Wrong capability module for {name}"
                actual = set(capability["sources"])
            else:
                actual = {spec["default"]}
            assert actual == expected[name], f"Wrong sources for {name}: catalog={actual}, contract={expected[name]}"


def run(command: list[str], *, cwd: Path, timeout: int = 240, check: bool = True) -> subprocess.CompletedProcess[str]:
    # Do not inherit project settings or Python paths from a developer shell.
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("OPENMARKETS_", "PYTHON", "UV_PROJECT_")) and key != "VIRTUAL_ENV"
    }
    # AssetFeed tools are opt-in; a placeholder publishes them so they are checked too.
    environment["ASSETFEED_API_KEY"] = "install-check-placeholder"
    result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"Command failed: {command!r}\n{result.stdout}\n{result.stderr}")
    return result


def wheel_tools(wheel: Path) -> dict[str, set[str]]:
    """Read actual published method declarations, without importing adapters."""
    with ZipFile(wheel) as archive:
        metadata_name = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        metadata = BytesParser().parsebytes(archive.read(metadata_name))
        assert not metadata.get_all("Provides-Extra", []), "The distribution must not publish extras"
        tools = {}
        for name in archive.namelist():
            if not name.startswith("openmarkets/services/") or not name.endswith(".py"):
                continue
            declarations = ast.parse(archive.read(name), filename=name)
            names = [
                node.name
                for node in ast.walk(declarations)
                if isinstance(node, ast.FunctionDef)
                and any(isinstance(decorator, ast.Name) and decorator.id == "tool" for decorator in node.decorator_list)
            ]
            if names:
                assert len(names) == len(set(names)), f"Duplicate tool declarations in {name}"
                tools[Path(name).stem] = set(names)
    return tools


def install(wheel: Path, root: Path, python: str) -> Path:
    directory = root / "venv"
    run(["uv", "venv", "--python", python, str(directory)], cwd=root)
    executable = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    run(["uv", "pip", "install", "--python", str(executable), str(wheel)], cwd=root)
    run(["uv", "pip", "check", "--python", str(executable)], cwd=root)
    return executable


def inspect_install(executable: Path, root: Path) -> dict:
    result = run(
        [
            str(executable),
            "-I",
            "-c",
            "import json; from importlib.metadata import distributions; "
            "from openmarkets.core.profiles import MODULES, PROFILE_NAMES, TOOL_CAPABILITIES; from openmarkets.core.config import Settings; "
            "print(json.dumps({'packages': sorted(d.metadata['Name'].lower().replace('_', '-') for d in distributions()), "
            "'modules': {name: {'default': spec.default_provider} "
            "for name, spec in MODULES.items()}, 'profiles': sorted(PROFILE_NAMES), 'default_profile': Settings().profile, 'capabilities': {name: {'module': cap.module, 'sources': cap.sources} for name,cap in TOOL_CAPABILITIES.items()}}))",
        ],
        cwd=root,
    )
    return json.loads(result.stdout)


def provider_probe(provider: str) -> None:
    """Run inside the installed environment, exercising MCP and real parsers."""
    import asyncio
    import sys
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import patch

    from mcp import Client

    from openmarkets.core.config import Settings
    from openmarkets.core.mcpserver import create_mcp

    class FixtureTransport:
        def __init__(self):
            self.urls = []
            self.closed = False

        def get(self, url, **kwargs):
            self.urls.append(url)
            if url.startswith("https://api.wsj.net/"):
                payload = {
                    "TimeInfo": {"Ticks": [1704067200000]},
                    "Series": [
                        {"SeriesId": "s1", "DataPoints": [[18.5]]},
                        {"SeriesId": "i_sma", "DataPoints": [[17.5]]},
                    ],
                }
            elif url == "https://data.sec.gov/submissions/CIK0000320193.json":
                payload = {"name": "Apple Inc.", "sic": "3571"}
            elif url == "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFF":
                return SimpleNamespace(status_code=200, text="observation_date,DFF\n2024-01-01,5.33\n")
            elif url == "https://api.assetfeed.com/api/v2/get_chart_data":
                payload = {
                    "data": {
                        "asset": {"name": "Apple Inc."},
                        "kind": "mentions",
                        "unit": "mentions per day",
                        "series": [{"date": "2024-01-01", "value": 5}],
                    }
                }
            elif url.startswith("https://fertilizerpricing.com/"):
                payload = [{"data": [[1704067200000, 512.75]]}]
            else:
                raise AssertionError(f"Unexpected network request: {url}")
            return SimpleNamespace(status_code=200, json=lambda: payload, raise_for_status=lambda: None)

        def close(self):
            self.closed = True

    scenarios = {
        "yahoo": ("get_info", {"ticker": "AAPL", "fields": ["currency"]}, "currency", "USD"),
        "wsj": ("get_volatility_vix", {}, "value", 18.5),
        "sec": ("get_sec_company_profile", {"ticker": "320193"}, "cik", "0000320193"),
        "fred": ("get_macroeconomic_series", {"series_id": "DFF"}, "latest_value", 5.33),
        "greenmarkets": ("get_fertilizer_price_index", {}, "latest_price", 512.75),
        "assetfeed": ("get_asset_mentions", {"identifier": "AAPL", "asset_class": "stock"}, "latest_value", 5),
    }
    transport = FixtureTransport()
    yahoo_patch = (
        patch("yfinance.Ticker", return_value=SimpleNamespace(info={"currency": "USD", "marketCap": 1000}))
        if provider == "yahoo"
        else nullcontext()
    )

    async def exercise():
        tool_name, arguments, field, expected = scenarios[provider]
        server = create_mcp(Settings(profile="full", providers=provider))
        async with Client(server) as client:
            result = await client.call_tool(tool_name, arguments)
            assert not result.is_error, result.content
            body = result.structured_content["result"] if provider == "yahoo" else result.structured_content
            assert body[field] == expected, body
            excluded = "get_info" if provider != "yahoo" else "get_sec_company_profile"
            rejected = await client.call_tool(excluded, {"ticker": "AAPL"})
            assert rejected.is_error, "Unselected provider remained callable"
        assert transport.closed
        assert len(transport.urls) == (0 if provider == "yahoo" else 1)
        if provider == "wsj":
            mixed = create_mcp(Settings(modules="stock,technical-analysis", providers="wsj"))
            async with Client(mixed) as client:
                names = {tool.name for tool in (await client.list_tools()).tools}
                assert names == {
                    "get_history",
                    "get_sma",
                    "get_ema",
                    "get_rsi",
                    "get_macd",
                    "get_bollinger_bands",
                    "get_technical_indicators",
                    "get_volatility_metrics",
                    "get_support_resistance_levels",
                }
                history = await client.call_tool("get_history", {"ticker": "AAPL"})
                assert not history.is_error, history.content
                assert history.structured_content["data_points"][0]["close"] == 18.5
                assert history.structured_content["source"] == "wsj"
                assert history.structured_content["adjustment"] == "wsj_native"
                sma = await client.call_tool("get_sma", {"ticker": "AAPL", "window": 1})
                assert not sma.is_error, sma.content
                assert sma.structured_content["data_points"][0]["value"] == 18.5
                rejected = await client.call_tool("get_history", {"ticker": "AAPL", "source": "yahoo"})
                assert rejected.is_error

    with patch("curl_cffi.requests.Session", return_value=transport), yahoo_patch:
        asyncio.run(exercise())
    if provider != "yahoo":
        assert not {"numpy", "pandas", "yfinance"}.intersection(sys.modules), "Unselected dependency was imported"


def verify_case(
    executable: Path, case: RuntimeCase, root: Path, tools: dict[str, set[str]], ownership: dict[str, set[str]]
) -> dict:
    installed = inspect_install(executable, root)
    verify_ownership(installed, tools, ownership)
    packages = set(installed["packages"])
    if case.name == "base":
        help_result = run([str(executable), "-I", "-m", "openmarkets", "--help"], cwd=root)
        assert "--modules" in help_result.stdout and "--providers" in help_result.stdout
        for provider in sorted({source for sources in ownership.values() for source in sources}):
            source = inspect.getsource(provider_probe) + f"\nprovider_probe({provider!r})\n"
            run([str(executable), "-I", "-c", source], cwd=root)

    profile_contract = expected_profile_tools()
    assert set(installed["profiles"]) == set(tools) | set(profile_contract) | {"full"}
    assert installed["default_profile"] == "full"
    profile = case.profile or "full"
    if case.modules:
        expected = {name for module in case.modules for name in tools[module]}
    elif profile == "full":
        expected = set(ownership)
    elif profile in profile_contract:
        expected = set(profile_contract[profile])
    else:
        expected = set(tools[profile])
    if case.providers:
        expected = {name for name in expected if ownership[name] & set(case.providers)}
    assert expected, case
    assert {"curl-cffi", "numpy", "pandas", "yfinance"} <= packages, packages

    command = [str(executable), "-I", "-m", "openmarkets", "--export-schema", "-"]
    if case.profile is not None:
        command.extend(["--profile", case.profile])
    if case.modules:
        command.extend(["--modules", ",".join(case.modules)])
    if case.providers:
        command.extend(["--providers", ",".join(case.providers)])
    result = run(command, cwd=root)
    schema = json.loads(result.stdout)
    names = [entry["name"] for entry in schema]
    assert len(names) == len(set(names)), f"Duplicate tools in {case.name}"
    assert set(names) == expected, f"{case.name}: missing={expected - set(names)}, unexpected={set(names) - expected}"
    assert all(entry["inputSchema"].get("additionalProperties") is False for entry in schema)
    return {"case": case.name, "packages": len(packages), "tools": len(names)}


def cases_for(profiles: set[str], providers: set[str]) -> list[RuntimeCase]:
    return [
        RuntimeCase("base"),
        *(RuntimeCase(f"provider-{provider}", providers=(provider,), profile="full") for provider in sorted(providers)),
        *(RuntimeCase(f"profile-{profile}", profile=profile) for profile in sorted(profiles)),
        RuntimeCase("combined-modules", modules=("sec", "macroeconomics")),
        RuntimeCase("combined-providers", providers=("wsj", "fred"), profile="full"),
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("--python", default=sys.executable, help="Interpreter or uv Python version for clean installs")
    parser.add_argument("--only", help="Comma-separated case names; omit to verify every runtime selection")
    parser.add_argument("--report", type=Path, help="Write successful results as JSON")
    args = parser.parse_args()
    wheel = args.wheel.resolve(strict=True)
    tools = wheel_tools(wheel)
    ownership = expected_tool_providers()
    assert sum(map(len, tools.values())) == 127
    results = []
    with tempfile.TemporaryDirectory(prefix="openmarkets-install-") as temporary:
        root = Path(temporary)
        executable = install(wheel, root, args.python)
        installed = inspect_install(executable, root)
        cases = cases_for(set(installed["profiles"]), {source for sources in ownership.values() for source in sources})
        if args.only:
            selected = set(args.only.split(","))
            assert selected <= {case.name for case in cases}, f"Unknown cases: {selected}"
            cases = [case for case in cases if case.name in selected]
        for case in cases:
            started = time.monotonic()
            print(f"Checking {case.name}...", flush=True)
            result = verify_case(executable, case, root, tools, ownership)
            result["seconds"] = round(time.monotonic() - started, 2)
            results.append(result)
            print(json.dumps(result), flush=True)
    if args.report:
        args.report.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(results)} runtime selections from one clean wheel installation.")


if __name__ == "__main__":
    main()
