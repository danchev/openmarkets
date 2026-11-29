"""Check default provider requirements and published wheel metadata."""

import shutil
import subprocess
import tomllib
from email.parser import BytesParser
from pathlib import Path
from zipfile import ZipFile

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]


def test_base_installs_all_providers_without_extras_or_self_references():
    assert not PROJECT.get("optional-dependencies")
    base = {canonicalize_name(Requirement(value).name) for value in PROJECT["dependencies"]}
    assert {"curl-cffi", "yfinance", "pandas", "numpy", "lxml", "soupsieve"} <= base
    assert PROJECT["name"] not in base


@pytest.fixture(scope="module")
def wheel_metadata(tmp_path_factory):
    uv = shutil.which("uv")
    assert uv, "Wheel metadata verification requires uv"
    directory = tmp_path_factory.mktemp("package-wheel")
    result = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(directory)], cwd=ROOT, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, result.stderr
    wheel = next(directory.glob("*.whl"))
    with ZipFile(wheel) as archive:
        name = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
        return BytesParser().parsebytes(archive.read(name))


def active_requirements(requirements, *, extra: str, python_version: str):
    environment = default_environment()
    environment.update(extra=extra, python_version=python_version, python_full_version=python_version + ".9")
    return {
        (canonicalize_name(requirement.name), tuple(sorted(requirement.extras)), str(requirement.specifier))
        for requirement in requirements
        if requirement.marker is None or requirement.marker.evaluate(environment)
    }


@pytest.mark.parametrize("python_version", ["3.11", "3.12", "3.13", "3.14"])
def test_built_wheel_has_no_extras_and_preserves_requirements_and_markers(wheel_metadata, python_version):
    assert not wheel_metadata.get_all("Provides-Extra", [])
    published = [Requirement(value) for value in wheel_metadata.get_all("Requires-Dist", [])]
    base = [Requirement(value) for value in PROJECT["dependencies"]]
    assert PROJECT["name"] not in {canonicalize_name(requirement.name) for requirement in published}
    assert active_requirements(published, extra="", python_version=python_version) == active_requirements(
        base, extra="", python_version=python_version
    )
    active_numpy = [
        specifier
        for name, _, specifier in active_requirements(base, extra="", python_version=python_version)
        if name == "numpy"
    ]
    assert len(active_numpy) == 1, f"NumPy version markers overlap or leave a gap on Python {python_version}"
    assert active_numpy == [
        {"3.11": ">=2.0.0", "3.12": ">=2.0.0", "3.13": ">=2.1.0", "3.14": ">=2.3.2"}[python_version]
    ]
