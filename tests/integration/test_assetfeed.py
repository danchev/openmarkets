"""AssetFeed tools through the MCP server, with a fake transport and invented values."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mcp import Client

from openmarkets.core.config import Settings
from openmarkets.core.mcpserver import create_mcp

KEY = "test-key-not-real"
TOOLS = {"get_asset_mentions", "get_asset_sentiment"}


def week() -> list[str]:
    """Seven days ending the day before yesterday, like a delayed daily series."""
    last = datetime.now(UTC).date() - timedelta(days=2)
    return [(last - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]


def reply(kind: str, values: list) -> dict:
    return {
        "success": True,
        "data": {
            "asset": {"class": "crypto", "identifier": "bitcoin", "name": "Bitcoin"},
            "kind": kind,
            "unit": "unit of " + kind,
            "days": 7,
            "series": [{"date": day, "value": value} for day, value in zip(week(), values, strict=True)],
        },
        "meta": None,
    }


class FakeSession:
    def __init__(self, payload=None, status: int = 200):
        self.payload = payload
        self.status = status
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))

        def body():
            if isinstance(self.payload, Exception):
                raise self.payload
            return self.payload

        return SimpleNamespace(status_code=self.status, json=body)

    def close(self):
        pass


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("ASSETFEED_API_KEY", KEY)


async def call(monkeypatch, session: FakeSession, tool: str, arguments: dict):
    monkeypatch.setattr("curl_cffi.requests.Session", MagicMock(return_value=session))
    server = create_mcp(Settings(modules="assetfeed"))
    async with Client(server) as client:
        return await client.call_tool(tool, arguments)


def text_of(result) -> str:
    return " ".join(block.text for block in result.content)


async def tool_names(**settings) -> set[str]:
    server = create_mcp(Settings(**settings))
    async with Client(server) as client:
        return {tool.name for tool in (await client.list_tools()).tools}


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [None, "", "   "])
async def test_tools_are_not_published_without_a_key(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("ASSETFEED_API_KEY", raising=False)
    else:
        monkeypatch.setenv("ASSETFEED_API_KEY", value)

    names = await tool_names()

    assert not TOOLS & names
    assert len(names) == 125


@pytest.mark.parametrize("selection", [{"modules": "assetfeed"}, {"providers": "assetfeed"}])
def test_asking_only_for_assetfeed_without_a_key_names_the_variable(monkeypatch, selection):
    monkeypatch.delenv("ASSETFEED_API_KEY", raising=False)

    with pytest.raises(ValueError, match="ASSETFEED_API_KEY"):
        create_mcp(Settings(**selection))


@pytest.mark.asyncio
async def test_a_key_adds_the_two_tools(key):
    assert len(await tool_names()) == 127
    assert await tool_names(providers="assetfeed") == TOOLS
    assert not TOOLS & await tool_names(providers="yahoo")
    assert not TOOLS & await tool_names(profile="overview")


@pytest.mark.asyncio
async def test_mentions_request_and_result(monkeypatch, key):
    session = FakeSession(reply("mentions", [40, 50, 60, 70, 80, 9, 11]))

    result = await call(
        monkeypatch, session, "get_asset_mentions", {"identifier": " bitcoin ", "asset_class": "crypto"}
    )

    assert not result.is_error, text_of(result)
    url, request = session.calls[0]
    assert url == "https://api.assetfeed.com/api/v2/get_chart_data"
    assert request["params"] == {"class": "crypto", "identifier": "bitcoin", "kind": "mentions", "days": 7}
    assert request["headers"]["Authorization"] == f"Bearer {KEY}"
    assert request["allow_redirects"] is False
    body = result.structured_content
    assert body["name"] == "Bitcoin"
    assert body["unit"] == "unit of mentions"
    assert [point["value"] for point in body["series"]] == [40, 50, 60, 70, 80, 9, 11]
    assert [point["date"] for point in body["series"]] == week()
    assert body["latest_date"] == week()[-1]
    assert body["latest_value"] == 11


@pytest.mark.asyncio
async def test_a_day_without_a_value_stays_empty_and_is_not_the_latest(monkeypatch, key):
    session = FakeSession(reply("index", [40, 42, None, 46, 48, 0, None]))

    result = await call(monkeypatch, session, "get_asset_sentiment", {"identifier": "bitcoin", "asset_class": "crypto"})

    assert not result.is_error, text_of(result)
    assert session.calls[0][1]["params"]["kind"] == "index"
    body = result.structured_content
    assert [point["value"] for point in body["series"]] == [40, 42, None, 46, 48, 0, None]
    assert body["latest_date"] == week()[-2]
    assert body["latest_value"] == 0


@pytest.mark.asyncio
async def test_a_week_without_values_has_no_latest_value(monkeypatch, key):
    session = FakeSession(reply("index", [None] * 7))

    result = await call(monkeypatch, session, "get_asset_sentiment", {"identifier": "bitcoin", "asset_class": "crypto"})

    assert not result.is_error, text_of(result)
    assert result.structured_content["latest_value"] is None
    assert result.structured_content["latest_date"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,payload,expected",
    [
        (401, {"success": False, "error": {"code": "invalid_api_key"}}, "rejected the API key"),
        (403, {"success": False, "error": {"code": "tier_restricted"}}, "use 7 or fewer"),
        (403, {"success": False, "error": {"code": "waitlist_access_required"}}, "refused this request"),
        (404, {}, "no data"),
        (422, {"success": False, "error": {"message": "No index for this asset"}}, "No index for this asset"),
        (
            429,
            {"success": False, "error": {"code": "credits_exhausted", "resets_at": "2030-01-01T00:00:00Z"}},
            "2030-01-01T00:00:00Z",
        ),
        (429, {"success": False, "error": {"code": "insufficient_credits"}}, "no requests left"),
        (429, {"success": False, "error": {"code": "member_limit_reached"}}, "no requests left"),
        (429, {"success": False, "error": {"code": "rate_limited"}}, "too many requests"),
        (429, ValueError("not json"), "no requests left"),
        (503, {}, "HTTP 503"),
        (302, {}, "HTTP 302"),
        (200, ValueError("not json"), "malformed"),
        (200, {"success": False}, "malformed"),
        (200, reply("mentions", [1] * 7), "malformed"),
        (200, reply("index", [50, 50, 50, 50, 50, 50, 101]), "malformed"),
        (200, reply("index", [50, 50, 50, 50, 50, 50, "50"]), "malformed"),
    ],
)
async def test_failures_are_errors_that_never_show_the_key(monkeypatch, key, status, payload, expected):
    session = FakeSession(payload, status)

    result = await call(monkeypatch, session, "get_asset_sentiment", {"identifier": "bitcoin", "asset_class": "crypto"})

    assert result.is_error
    assert expected in text_of(result)
    assert KEY not in text_of(result)


@pytest.mark.asyncio
async def test_an_empty_identifier_is_refused_before_any_request(monkeypatch, key):
    session = FakeSession(reply("mentions", [1] * 7))

    result = await call(monkeypatch, session, "get_asset_mentions", {"identifier": " ", "asset_class": "stock"})

    assert result.is_error
    assert session.calls == []
