"""SDK adaptation must keep schemas and actual dispatch restrictions aligned."""

from types import SimpleNamespace
from typing import Annotated, Literal
from unittest.mock import Mock

import pytest
from mcp import Client
from mcp.server import MCPServer
from pydantic import AfterValidator, Field, WithJsonSchema

from openmarkets.core.mcp_compat import configure_tool_arguments


@pytest.mark.asyncio
async def test_same_function_has_independent_strict_contracts_on_two_servers():
    calls = []

    def lookup(source: Literal["yahoo", "wsj"] | None = None) -> str:
        calls.append(source)
        return source or "auto"

    first, second = MCPServer("first"), MCPServer("second")
    for server in (first, second):
        server.tool()(lookup)
    configure_tool_arguments(first, {"lookup": ("wsj",)})
    configure_tool_arguments(second, {"lookup": ("yahoo", "wsj")})

    async with Client(first) as client:
        tool = (await client.list_tools()).tools[0]
        assert tool.input_schema["additionalProperties"] is False
        assert tool.input_schema["properties"]["source"]["anyOf"][0]["const"] == "wsj"
        assert (await client.call_tool("lookup", {"source": "yahoo"})).is_error
        assert (await client.call_tool("lookup", {"typo": True})).is_error
        assert calls == []
        assert not (await client.call_tool("lookup", {})).is_error
        assert not (await client.call_tool("lookup", {"source": "wsj"})).is_error
    async with Client(second) as client:
        tool = (await client.list_tools()).tools[0]
        assert set(tool.input_schema["properties"]["source"]["anyOf"][0]["enum"]) == {"yahoo", "wsj"}
        assert not (await client.call_tool("lookup", {"source": "yahoo"})).is_error
    assert calls == [None, "wsj", "yahoo"]


@pytest.mark.parametrize("manager", [None, SimpleNamespace(), SimpleNamespace(list_tools=lambda: {})])
def test_incompatible_sdk_manager_fails_closed(monkeypatch, manager):
    server = MCPServer("incompatible")
    monkeypatch.setattr(server, "_tool_manager", manager)
    with pytest.raises(RuntimeError, match="MCP SDK"):
        configure_tool_arguments(server)


def test_incompatible_sdk_argument_metadata_fails_closed(monkeypatch):
    server = MCPServer("incompatible")
    monkeypatch.setattr(server, "_tool_manager", SimpleNamespace(list_tools=lambda: [SimpleNamespace()]))
    with pytest.raises(RuntimeError, match="argument model"):
        configure_tool_arguments(server)


@pytest.mark.parametrize("choices", [(), ("wsj",)])
def test_inconsistent_source_contract_fails_closed(choices):
    server = MCPServer("inconsistent")

    @server.tool()
    def lookup() -> str:
        return "result"

    with pytest.raises(RuntimeError, match="source contract"):
        configure_tool_arguments(server, {"lookup": choices})


@pytest.mark.parametrize("default", ["wsj", "yahoo", ...])
def test_a_routed_tool_must_leave_an_omitted_source_to_the_servers_preference(default):
    """A default in the signature would answer for the server: another source, or one it has not enabled."""
    server = MCPServer("defaulted")

    def lookup(source: str | None = default) -> str:
        return "result"

    server.tool()(lookup)
    with pytest.raises(RuntimeError, match="source contract for MCP tool lookup: source must default to None"):
        configure_tool_arguments(server, {"lookup": ("wsj",)})


@pytest.mark.parametrize(
    "annotation",
    [
        Annotated[str | None, Field(max_length=3)],
        Annotated[str | None, AfterValidator(lambda value: value)],
        Annotated[str | None, WithJsonSchema({"type": "string"})],
    ],
)
def test_a_routed_tools_source_must_not_carry_its_own_constraints(annotation):
    """They would survive the restricted annotation and refuse a source that the schema offers."""
    server = MCPServer("constrained")

    def lookup(source=None) -> str:
        return "result"

    lookup.__annotations__["source"] = annotation
    server.tool()(lookup)
    with pytest.raises(RuntimeError, match="lookup: source must not carry its own constraints"):
        configure_tool_arguments(server, {"lookup": ("wsj", "yahoo")})


@pytest.mark.parametrize("alias", [{"alias": "src"}, {"validation_alias": "src"}])
def test_a_routed_tools_source_must_be_published_under_that_name(alias):
    server = MCPServer("aliased")

    def lookup(source=None) -> str:
        return "result"

    lookup.__annotations__["source"] = Annotated[str | None, Field(**alias)]
    server.tool()(lookup)
    with pytest.raises(RuntimeError, match="lookup: source must not have an alias"):
        configure_tool_arguments(server, {"lookup": ("wsj", "yahoo")})


@pytest.mark.parametrize("note", ["Provider to ask", Field(description="Provider to ask")])
def test_a_described_source_argument_is_accepted(note):
    server = MCPServer("described")

    def lookup(source=None) -> str:
        return "result"

    lookup.__annotations__["source"] = Annotated[str | None, note]
    server.tool()(lookup)
    configure_tool_arguments(server, {"lookup": ("wsj", "yahoo")})


def test_publication_spies_need_no_sdk_adaptation():
    registrar = Mock()
    configure_tool_arguments(registrar)
    assert registrar.mock_calls == []
