"""Shared fixtures for integration tests."""

import os
import sys

import pytest
from mcp import StdioServerParameters


@pytest.fixture
def uv_index() -> str:
    """Get UV_INDEX environment variable for server startup."""
    return os.environ.get("UV_INDEX", "")


@pytest.fixture
def mcp_server_params(uv_index: str) -> StdioServerParameters:
    """Run complete-surface protocol and live checks with explicit full access."""
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "openmarkets", "--transport", "stdio", "--profile", "full"],
        env={"UV_INDEX": uv_index},
    )
