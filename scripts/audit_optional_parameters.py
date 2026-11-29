"""Record explicit optional-argument probes against a full live MCP server.

Run: uv run --frozen python scripts/audit_optional_parameters.py --report /tmp/optional-audit.json
This measures explicit argument and schema coverage, not exhaustive semantics or
numerical correctness. All requests are reads, but they contact real providers.
"""

import argparse
import asyncio
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator
from mcp import Client

# Representative values, not an alternative tool catalog: schemas determine
# which parameters exist. New parameters without a probe value fail explicitly.
VALUES = {
    "ticker": "AAPL",
    "tickers": ["AAPL", "MSFT", "GOOG"],
    "symbol": "GOLD",
    "maturity": "10Y",
    "pair": "EURUSD",
    "series_id": "INDPRO",
    "sector": "technology",
    "industry": "software-application",
    "query": "day_gainers",
    "period": "6mo",
    "interval": "1wk",
    "timeframe": "P1M",
    "step": "P1D",
    "limit": 2,
    "count": 3,
    "offset": 20,
    "region": "GB",
    "source": "yahoo",
    "adjusted": True,
    "extended_hours": True,
    "annualization_factor": 365,
    "weights": [0.5, 0.3, 0.2],
    "benchmark": "QQQ",
    "risk_free_rate": 0.05,
    "window": 10,
    "multiplier": 2.5,
    "fast_window": 10,
    "slow_window": 20,
    "signal_window": 5,
    "rsi_window": 20,
    "oversold_threshold": 25,
    "overbought_threshold": 75,
    "initial_capital": 20000,
    "slippage_bps": 5,
    "fields": ["longName"],
    "freq": "monthly",
    "periods": 6,
    "concept": "EPS",
    "form_type": "4",
    "moneyness_range": 0.2,
}


def arguments(name, schema, expiration):
    values = {**VALUES, "expiration": expiration, "expiration_date": expiration}
    if name == "get_crypto_history":
        values["ticker"] = "BTC-USD"
    if name == "get_crypto_fear_greed_proxy":
        values["tickers"] = ["BTC-USD", "ETH-USD"]
    if name.startswith("get_sec_"):
        values["query"] = "AAPL"
    if name in {"get_global_indices", "get_volatility_vix"}:
        values["source"] = "wsj"
    if name.startswith("get_") and "limit" in schema["properties"] and not name.startswith("get_sec_"):
        values["limit"] = 5
    if name == "get_support_resistance_levels":
        values["period"] = "3mo"
    if name == "get_history":
        values.update(period="5d", interval="5m")
    return {key: values[key] for key in schema["properties"]}


def unwrap(result):
    body = result.structured_content
    return body["result"] if isinstance(body, dict) and set(body) == {"result"} else body


def observation_lists(value):
    """Find history collections; dated cross-sectional index quotes are not a time series."""
    if isinstance(value, dict):
        for name, child in value.items():
            if isinstance(child, list) and (
                name in {"data_points", "history"} or name.endswith("_history") or name.startswith("history_")
            ):
                yield child
            else:
                yield from observation_lists(child)
    elif isinstance(value, list):
        for child in value:
            yield from observation_lists(child)


async def audit(url, report_path):
    report = {"started_at": datetime.now(timezone.utc).isoformat(), "url": url, "calls": []}
    try:
        async with Client(url) as client:
            report["server_info"] = client.server_info.model_dump(by_alias=True)
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            inventory = {
                name: {
                    key: value.get("default")
                    for key, value in tool.input_schema["properties"].items()
                    if key not in tool.input_schema.get("required", [])
                }
                for name, tool in tools.items()
            }
            inventory = {name: params for name, params in inventory.items() if params}
            report["optional_parameters"] = inventory
            report["tool_count"] = len(tools)
            dates = await client.call_tool("get_option_expiration_dates", {"ticker": "AAPL"})
            if dates.is_error:
                raise RuntimeError("Cannot obtain an actual option expiration")
            expiration = str(unwrap(dates)[0]["date"])[:10]
            for name, optional in sorted(inventory.items()):
                started = time.monotonic()
                record = {"tool": name, "optional_parameters": list(optional)}
                try:
                    args = arguments(name, tools[name].input_schema, expiration)
                    record["arguments"] = args
                    record["explicit_default_values"] = [
                        key for key, default in optional.items() if args[key] == default
                    ]
                    record["nondefault_values"] = [key for key, default in optional.items() if args[key] != default]
                    result = await client.call_tool(name, args)
                    if result.is_error:
                        raise RuntimeError(str(result.content))
                    Draft202012Validator(tools[name].output_schema).validate(result.structured_content)
                    body = unwrap(result)
                    if isinstance(body, list) and "limit" in args:
                        assert len(body) <= args["limit"], "limit is an upper bound"
                    series = list(observation_lists(body))
                    for points in series:
                        if points and "date" in points[0]:
                            dates = [datetime.fromisoformat(point["date"]) for point in points]
                            assert dates == sorted(set(dates)), "observations must be ordered and unique"
                        if "limit" in args:
                            assert len(points) <= args["limit"]
                        assert all(point.get("value") is None or math.isfinite(point["value"]) for point in points)
                    if name.startswith("get_") and "limit" in args and not name.startswith("get_sec_"):
                        assert any(series), "No nonempty macro history matched the audit observation-list convention"
                    if name == "get_options_by_moneyness":
                        width, price = args["moneyness_range"], body["current_price"]
                        lower, upper = price * (1 - width), price * (1 + width)
                        assert math.isclose(body["price_range"]["min"], lower)
                        assert math.isclose(body["price_range"]["max"], upper)
                        assert body["calls"] or body["puts"]
                        assert all(lower <= row["strike"] <= upper for row in body["calls"] + body["puts"])
                    if name == "get_sec_recent_filings":
                        assert body and all(row["form"] == args["form_type"] for row in body)
                    if name in {"get_sector_overview", "get_industry_overview"}:
                        baseline = await client.call_tool(name, {**args, "region": "US"})
                        assert not baseline.is_error
                        record["us_overview_snapshot"] = baseline.structured_content
                        record["overview_snapshots_equal"] = body == unwrap(baseline)
                    if name == "get_sec_cik_lookup":
                        assert any(row["ticker"] == "AAPL" for row in body)
                    if name == "get_info":
                        assert set(body) == {"longName"} and body["longName"]
                    if name == "get_all_industries":
                        assert "semiconductors" in body
                    if name in {"get_sector_top_etfs", "get_sector_top_mutual_funds"}:
                        assert body == [], "non-US fund listings are unavailable upstream"
                    record.update(status="pass", response=result.structured_content)
                except Exception as error:
                    record.update(status="fail", error=str(error))
                record["seconds"] = round(time.monotonic() - started, 3)
                report["calls"].append(record)
                print(f"{record['status']}: {name}", flush=True)
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        report["summary"] = {
            "completed": bool(report.get("optional_parameters"))
            and len(report["calls"]) == len(report["optional_parameters"]),
            "tools_with_optional_parameters": len(report.get("optional_parameters", {})),
            "optional_parameter_slots": sum(map(len, report.get("optional_parameters", {}).values())),
            "passed_calls": sum(row["status"] == "pass" for row in report["calls"]),
            "failed_calls": sum(row["status"] == "fail" for row in report["calls"]),
            "successful_explicit_slots": sum(
                len(row["optional_parameters"]) for row in report["calls"] if row["status"] == "pass"
            ),
            "successful_nondefault_slots": sum(
                len(row.get("nondefault_values", [])) for row in report["calls"] if row["status"] == "pass"
            ),
            "scope": "One explicit argument set per tool; schema checks and selected predicates, not exhaustive semantics.",
        }
        report_path.write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"]))
    return 1 if report["summary"]["failed_calls"] or not report["summary"]["completed"] else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://api.openmarkets.dev/mcp")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(audit(args.url, args.report)))
