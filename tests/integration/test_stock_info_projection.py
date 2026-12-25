"""Stock projections preserve public aliases and the MCP result envelope."""

from unittest.mock import Mock

import pytest
from mcp import Client
from mcp.server import MCPServer

from openmarkets.providers.yahoo.services.stock import StockService
from openmarkets.schemas.stock import StockInfo


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (["longName"], {"longName": "Apple Inc."}),
        (["longName", "marketCap"], {"longName": "Apple Inc.", "marketCap": 100}),
        (["trailingPE"], {"trailingPE": None}),
        ([], {}),
    ],
)
async def test_requested_fields_are_the_only_serialized_fields(fields, expected):
    repository = Mock()
    repository.get_info.return_value = StockInfo(longName="Apple Inc.", marketCap=100)
    service = StockService(repository=repository)
    assert service.get_info("AAPL", fields=fields) == expected
    server = MCPServer("projection-test")
    service.register_tool_methods(server, include=frozenset({"get_info"}))
    async with Client(server) as client:
        result = await client.call_tool("get_info", {"ticker": "AAPL", "fields": fields})
        assert not result.is_error
        assert result.structured_content == {"result": expected}
    if not fields:
        repository.get_info.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", [["long_name"], ["doesNotExist"], ["longName", "doesNotExist"]])
async def test_unknown_fields_fail_before_provider_io(fields):
    repository = Mock()
    service = StockService(repository=repository)
    with pytest.raises(ValueError, match="Unknown stock info fields"):
        service.get_info("AAPL", fields=fields)
    server = MCPServer("projection-test")
    service.register_tool_methods(server, include=frozenset({"get_info"}))
    async with Client(server) as client:
        result = await client.call_tool("get_info", {"ticker": "AAPL", "fields": fields})
        assert result.is_error
        assert "Unknown stock info fields" in result.content[0].text
    repository.get_info.assert_not_called()


@pytest.mark.asyncio
async def test_omitting_fields_preserves_the_full_model_and_wire_envelope():
    repository = Mock()
    model = StockInfo(longName="Apple Inc.", marketCap=100)
    repository.get_info.return_value = model
    service = StockService(repository=repository)
    assert service.get_info("AAPL") is model
    server = MCPServer("projection-test")
    service.register_tool_methods(server, include=frozenset({"get_info"}))
    async with Client(server) as client:
        result = await client.call_tool("get_info", {"ticker": "AAPL"})
        assert not result.is_error
        assert result.structured_content == {"result": model.model_dump(mode="json", by_alias=True)}
