"""Exercise provider decoding and failure semantics through real MCP dispatch."""

from types import SimpleNamespace
from unittest.mock import Mock

import pandas as pd
import pytest
from mcp import Client

from openmarkets.core.config import Settings
from openmarkets.core.mcpserver import create_mcp


@pytest.mark.asyncio
async def test_provider_decode_failure_is_an_error_and_does_not_poison_the_cache(monkeypatch):
    common = {"period": "0q", "buy": 5, "hold": 3, "sell": 1, "strongSell": 0}
    payloads = iter(
        [
            pd.DataFrame([{**common, "strongBuy": "not numeric"}]),
            pd.DataFrame([{**common, "strongBuy": 120}]),
        ]
    )
    fetch = Mock(side_effect=lambda: SimpleNamespace(recommendations_summary=next(payloads)))
    monkeypatch.setattr("yfinance.Ticker", lambda *args, **kwargs: fetch())
    server = create_mcp(Settings(modules="analysis", providers="yahoo"))
    async with Client(server) as client:
        failed = await client.call_tool("get_analyst_recommendations", {"ticker": "AAPL"})
        assert failed.is_error
        assert len(server.provider_runtime.cache) == 0
        recovered = await client.call_tool("get_analyst_recommendations", {"ticker": "AAPL"})
        repeated = await client.call_tool("get_analyst_recommendations", {"ticker": "AAPL"})
        assert not recovered.is_error and not repeated.is_error
        assert recovered.structured_content == repeated.structured_content
        assert "120" in recovered.content[0].text
        assert fetch.call_count == 2
        assert len(server.provider_runtime.cache) == 1


@pytest.mark.asyncio
async def test_missing_history_and_invalid_inputs_remain_distinct_over_mcp(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker", lambda *args, **kwargs: SimpleNamespace(history=lambda **kw: pd.DataFrame()))
    server = create_mcp(Settings(modules="technical_analysis", providers="yahoo"))
    async with Client(server) as client:
        unavailable = await client.call_tool("get_volatility_metrics", {"ticker": "AAPL"})
        assert unavailable.is_error
        invalid = await client.call_tool("get_volatility_metrics", {"ticker": "AAPL", "annualization_factor": 0})
        assert invalid.is_error
        assert any("annualization_factor" in item.text for item in invalid.content if item.type == "text")
        assert invalid.content != unavailable.content


@pytest.mark.asyncio
@pytest.mark.parametrize("attribute,column", [("dividends", "Dividends"), ("splits", "Stock Splits")])
async def test_event_frames_recover_after_malformed_dates_over_mcp(monkeypatch, attribute, column):
    frames = iter(
        [
            pd.DataFrame({column: [0.25]}, index=pd.DatetimeIndex([pd.NaT])),
            pd.DataFrame({column: [0.25]}, index=pd.DatetimeIndex(["2024-01-02"], tz="America/New_York")),
        ]
    )
    fetch = Mock(side_effect=lambda: SimpleNamespace(**{attribute: next(frames)}))
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: fetch())
    server = create_mcp(Settings(modules="stock", providers="yahoo"))
    async with Client(server) as client:
        failed = await client.call_tool(f"get_{attribute}", {"ticker": "AAPL"})
        assert failed.is_error
        assert len(server.provider_runtime.cache) == 0
        recovered = await client.call_tool(f"get_{attribute}", {"ticker": "AAPL"})
        assert not recovered.is_error
        date_key = "Date" if attribute == "dividends" else "date"
        value_key = "Dividends" if attribute == "dividends" else "stock_splits"
        assert recovered.structured_content == {"result": [{date_key: "2024-01-02T00:00:00-05:00", value_key: 0.25}]}
        assert fetch.call_count == 2
        assert len(server.provider_runtime.cache) == 0


@pytest.mark.asyncio
async def test_mcp_sector_enum_formats_as_a_provider_identifier(monkeypatch):
    requested = []

    def sector_data(key, session=None, region="US"):
        requested.append((f"/sectors/{key}", region))
        return SimpleNamespace(
            top_companies=pd.DataFrame([{"symbol": "EXAMPLE.L", "name": "Example", "market weight": 0.1}]).set_index(
                "symbol"
            )
        )

    monkeypatch.setattr("yfinance.Sector", sector_data)
    server = create_mcp(Settings(modules="sector_industry", providers="yahoo"))
    async with Client(server) as client:
        result = await client.call_tool("get_sector_top_companies", {"sector": "technology", "region": "GB"})
        assert not result.is_error
        assert result.structured_content["result"][0]["symbol"] == "EXAMPLE.L"
        assert requested == [("/sectors/technology", "GB")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,attribute,valid,expected",
    [
        ("get_fund_info", "info", {"symbol": "SPY", "currency": "USD"}, "USD"),
        ("get_fund_sector_weighting", "sector_weightings", {"technology": 0.25}, "0.25"),
        ("get_fund_overview", "fund_overview", {"categoryName": "Large Blend"}, "Large Blend"),
        ("get_fund_asset_class_holdings", "asset_classes", {"stockPosition": 0.75}, "0.75"),
        ("get_fund_operations", "fund_operations", {"Annual Report Expense Ratio": 0.001}, "0.001"),
    ],
)
async def test_malformed_fund_singletons_are_errors_over_mcp(monkeypatch, method, attribute, valid, expected):
    payloads = iter([{"provider_changed_field": 123}, valid])

    def ticker(*args, **kwargs):
        payload = next(payloads)
        return SimpleNamespace(info=payload, get_funds_data=lambda: SimpleNamespace(**{attribute: payload}))

    fetch = Mock(side_effect=ticker)
    monkeypatch.setattr("yfinance.Ticker", fetch)
    server = create_mcp(Settings(modules="funds", providers="yahoo"))
    async with Client(server) as client:
        malformed = await client.call_tool(method, {"ticker": "SPY"})
        assert malformed.is_error
        recovered = await client.call_tool(method, {"ticker": "SPY"})
        assert not recovered.is_error
        assert expected in recovered.content[0].text
        assert fetch.call_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool,attribute,metrics",
    [
        ("get_industry_top_growth_companies", "top_growth_companies", {"growth estimate": 49.0}),
        (
            "get_industry_top_performing_companies",
            "top_performing_companies",
            {"last price": 448.5, "target price": 6.7},
        ),
    ],
)
async def test_regional_rankings_preserve_missing_labels_without_fabricating_data(
    monkeypatch, tool, attribute, metrics
):
    frame = pd.DataFrame(
        [{"name": None, "ytd return": float("nan"), **metrics}], index=pd.Index(["EXAMPLE.L"], name="symbol")
    )
    monkeypatch.setattr("yfinance.Industry", lambda *a, **kw: SimpleNamespace(**{attribute: frame}))
    async with Client(create_mcp(Settings(modules="sector_industry", providers="yahoo"))) as client:
        result = await client.call_tool(tool, {"industry": "software-application", "region": "GB"})
        assert not result.is_error
        row = result.structured_content["result"][0]
        assert row["symbol"] == "EXAMPLE.L"
        assert row["name"] is None and row["ytd return"] is None
        for name, value in metrics.items():
            assert row[name] == value
        frame["ytd return"] = ["invalid-number"]
        failed = await client.call_tool(tool, {"industry": "software-application", "region": "GB"})
        # These service operations are uncached; malformed supplied values stay errors.
        assert failed.is_error


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [{}, {"target price": None}, {"target price": float("nan")}])
async def test_regional_performance_keeps_uncovered_companies_in_schema_valid_results(monkeypatch, target):
    frame = pd.DataFrame(
        [{"name": None, "ytd return": None, "last price": 86.0, **target}],
        index=pd.Index(["SWC.L"], name="symbol"),
    )
    monkeypatch.setattr("yfinance.Industry", lambda *a, **kw: SimpleNamespace(top_performing_companies=frame))
    async with Client(create_mcp(Settings(modules="sector_industry", providers="yahoo"))) as client:
        result = await client.call_tool(
            "get_industry_top_performing_companies", {"industry": "software-application", "region": "GB"}
        )
        assert not result.is_error
        assert result.structured_content == {
            "result": [{"symbol": "SWC.L", "name": None, "ytd return": None, "last price": 86.0, "target price": None}]
        }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool,attribute,metrics,field,bad",
    [
        (
            "get_industry_top_growth_companies",
            "top_growth_companies",
            {"growth estimate": 0.1},
            "growth estimate",
            float("nan"),
        ),
        (
            "get_industry_top_performing_companies",
            "top_performing_companies",
            {"last price": 86.0, "target price": 1.8},
            "last price",
            float("nan"),
        ),
        (
            "get_industry_top_performing_companies",
            "top_performing_companies",
            {"last price": 86.0, "target price": 1.8},
            "target price",
            float("inf"),
        ),
        (
            "get_industry_top_performing_companies",
            "top_performing_companies",
            {"last price": 86.0, "target price": 1.8},
            "target price",
            "invalid-number",
        ),
    ],
)
async def test_regional_rankings_reject_invalid_metrics_before_json_serialization(
    monkeypatch, tool, attribute, metrics, field, bad
):
    frame = pd.DataFrame(
        [{"name": None, "ytd return": None, **metrics, field: bad}],
        index=pd.Index(["EXAMPLE.L"], name="symbol"),
    )
    monkeypatch.setattr("yfinance.Industry", lambda *a, **kw: SimpleNamespace(**{attribute: frame}))
    async with Client(create_mcp(Settings(modules="sector_industry", providers="yahoo"))) as client:
        result = await client.call_tool(tool, {"industry": "software-application", "region": "GB"})
        assert result.is_error
