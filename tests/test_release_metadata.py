"""Release launchers must retain the default provider installation."""

import base64
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
check_release = runpy.run_path(str(ROOT / "scripts/check_release.py"))["check"]


@pytest.fixture
def release_tree(tmp_path):
    for name in ("pyproject.toml", "server.json", "README.md"):
        shutil.copyfile(ROOT / name, tmp_path / name)
    for name in (".claude-plugin", "plugins"):
        shutil.copytree(ROOT / name, tmp_path / name)
    return tmp_path


def test_release_launchers_install_all_providers(release_tree):
    check_release(release_tree)
    readme = (release_tree / "README.md").read_text(encoding="utf-8")
    encoded = re.search(r"install-mcp\?name=openmarkets&config=([A-Za-z0-9+/=]+)", readme)
    assert encoded is not None
    cursor_config = json.loads(base64.b64decode(encoded.group(1)))
    plugin = json.loads((release_tree / "plugins/openmarkets/.mcp.json").read_text(encoding="utf-8"))["mcpServers"][
        "openmarkets"
    ]
    assert cursor_config == {"command": plugin["command"], "args": plugin["args"]}


@pytest.mark.parametrize("value", [None, "openmarkets==0.0.0", "openmarkets[all]=={version}"])
def test_registry_cannot_drop_or_mismatch_full_install(release_tree, value):
    path = release_tree / "server.json"
    registry = json.loads(path.read_text(encoding="utf-8"))
    package = registry["packages"][0]
    if value is None:
        package.pop("runtimeArguments")
    else:
        package["runtimeArguments"][0]["value"] = value.format(version=registry["version"])
    path.write_text(json.dumps(registry), encoding="utf-8")
    with pytest.raises(ValueError, match="Registry launcher must install the matching package version"):
        check_release(release_tree)


def test_plugin_rejects_obsolete_extras(release_tree):
    path = release_tree / "plugins/openmarkets/.mcp.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["mcpServers"]["openmarkets"]["args"] = ["--from", "openmarkets[all]@latest", "openmarkets"]
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError, match="Plugin launcher differs"):
        check_release(release_tree)


@pytest.mark.parametrize("wrapper", ["mkt", "mcp-server-yfinance"])
def test_legacy_wrappers_install_default_server(wrapper):
    metadata = tomllib.loads((ROOT / "other" / wrapper / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = [Requirement(value) for value in metadata["project"]["dependencies"]]
    openmarkets = next(dependency for dependency in dependencies if dependency.name == "openmarkets")
    assert not openmarkets.extras
    assert "0.1.0b1" in openmarkets.specifier
    assert "0.1.0a0" not in openmarkets.specifier


@pytest.fixture(scope="module", params=["mkt", "mcp-server-yfinance"])
def wrapper_wheel(request, tmp_path_factory):
    directory = tmp_path_factory.mktemp("wrapper-wheel")
    result = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(directory)],
        cwd=ROOT / "other" / request.param,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return next(directory.glob("*.whl")), request.param


@pytest.mark.parametrize("operation", ["load", "stdio-eof"])
def test_built_wrapper_entrypoint_loads_safely_and_returns_cleanly(wrapper_wheel, operation, tmp_path):
    wheel, distribution_name = wrapper_wheel
    # Import the actual wheel in a fresh process. Existing test-environment
    # dependencies supply OpenMarkets; the wrapper itself must come from its wheel.
    script = """
import sys
from importlib.metadata import distribution
from unittest.mock import patch
wheel, name, operation = sys.argv[1:]
sys.path.insert(0, wheel)
entry = next(item for item in distribution(name).entry_points if item.group == 'console_scripts')
sys.argv = [name]
if operation == 'load':
    with patch('openmarkets.core.server.main') as server_main:
        main = entry.load()
        server_main.assert_not_called()
        main()
        server_main.assert_called_once_with()
else:
    entry.load()()
print('launcher-completed')
"""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("OPENMARKETS_")}
    result = subprocess.run(
        [sys.executable, "-c", script, str(wheel), distribution_name, operation],
        cwd=tmp_path,
        env=environment,
        input="",
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "launcher-completed"
    assert "Traceback" not in result.stderr
