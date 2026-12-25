"""Repository layer for fixed income, bond yields, and yield curves."""

from datetime import datetime, timezone
from typing import Protocol

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, provider_operation
from openmarkets.providers.wsj.client import decode_wsj_series, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.schemas.fixed_income import (
    FixedIncomeHistory,
    GlobalSovereignYields,
    SovereignYieldQuote,
    TreasuryYieldCurve,
    TreasuryYieldPoint,
)

BENCHMARK_MATURITIES = [
    ("1M", "US01M"),
    ("3M", "US03M"),
    ("6M", "US06M"),
    ("1Y", "US01Y"),
    ("2Y", "US02Y"),
    ("5Y", "US05Y"),
    ("10Y", "US10Y"),
    ("30Y", "US30Y"),
]


class FixedIncomeRepository(Protocol):
    """Structural type for fixed income data access."""

    def get_treasury_yield_curve(self) -> TreasuryYieldCurve: ...

    def get_global_sovereign_yields(self) -> GlobalSovereignYields: ...

    def get_yield_history(
        self,
        maturity: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> FixedIncomeHistory: ...


class WSJFixedIncomeRepository(ProviderAdapter):
    """Fixed income repository backed by WSJ Michelangelo API."""

    @provider_operation
    def get_yield_history(
        self,
        maturity: str,
        timeframe: str = "P1Y",
        step: str = "P1D",
    ) -> FixedIncomeHistory:
        """Fetch historical yield timeseries for a given maturity."""
        session = self.session
        norm_mat = maturity.upper().replace("-", "").replace(" ", "")
        if not norm_mat.startswith("US") and len(norm_mat) <= 3:
            norm_mat = f"US{norm_mat}"

        wsj_key, name, _, _ = resolve_wsj_key(norm_mat)
        raw = fetch_wsj_timeseries(
            wsj_key=wsj_key,
            step=step,
            timeframe=timeframe,
            datatypes=["Last"],
            session=session,
        )

        ticks, datapoints = decode_wsj_series(raw, fields=("Last",))

        points: list[TreasuryYieldPoint] = []
        for ts, vals in zip(ticks, datapoints, strict=False):
            if not vals or vals[0] is None:
                continue
            dt_str = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
            val = float(vals[0])
            points.append(
                TreasuryYieldPoint(
                    maturity=maturity,
                    name=name,
                    yield_percent=round(val, 3),
                    date=dt_str,
                    timestamp=ts,
                )
            )

        return FixedIncomeHistory(
            maturity=maturity,
            name=name,
            data_points=points,
        )

    @provider_operation
    def get_treasury_yield_curve(self) -> TreasuryYieldCurve:
        """Fetch current snapshot of the US Treasury yield curve."""
        yield_points: list[TreasuryYieldPoint] = []
        yield_by_mat: dict[str, float] = {}
        dates_by_mat: dict[str, str] = {}

        for label, symbol in BENCHMARK_MATURITIES:
            history = self.get_yield_history(maturity=symbol, timeframe="D7", step="P1D")
            if history.data_points:
                latest = history.data_points[-1]
                yield_points.append(
                    TreasuryYieldPoint(
                        maturity=label,
                        name=history.name,
                        yield_percent=latest.yield_percent,
                        date=latest.date,
                        timestamp=latest.timestamp,
                    )
                )
                yield_by_mat[label] = latest.yield_percent
                dates_by_mat[label] = latest.date

        # Calculate key recession indicator spreads
        spread_2y_10y = None
        spread_3m_10y = None
        is_inverted = None

        if "2Y" in yield_by_mat and "10Y" in yield_by_mat and dates_by_mat["2Y"] == dates_by_mat["10Y"]:
            spread_2y_10y = round((yield_by_mat["10Y"] - yield_by_mat["2Y"]) * 100, 2)
            is_inverted = spread_2y_10y < 0.0

        if "3M" in yield_by_mat and "10Y" in yield_by_mat and dates_by_mat["3M"] == dates_by_mat["10Y"]:
            spread_3m_10y = round((yield_by_mat["10Y"] - yield_by_mat["3M"]) * 100, 2)

        if not yield_points:
            raise DataUnavailableError("No Treasury yield observations are available.")

        return TreasuryYieldCurve(
            as_of_date=max(dates_by_mat.values()),
            mixed_observation_dates=len(set(dates_by_mat.values())) > 1,
            missing_maturities=[label for label, _ in BENCHMARK_MATURITIES if label not in yield_by_mat],
            yields=yield_points,
            spread_2y_10y_bps=spread_2y_10y,
            spread_3m_10y_bps=spread_3m_10y,
            is_inverted=is_inverted,
        )

    @provider_operation
    def get_global_sovereign_yields(self) -> GlobalSovereignYields:
        """Fetch comparison snapshot of 10-year benchmark sovereign yields across major economies."""
        benchmarks = [
            ("United States", "US10Y"),
            ("Germany", "DE10Y"),
            ("United Kingdom", "UK10Y"),
            ("Japan", "JP10Y"),
            ("Canada", "CA10Y"),
            ("France", "FR10Y"),
            ("Italy", "IT10Y"),
            ("Australia", "AU10Y"),
            ("Spain", "ES10Y"),
        ]

        quotes: list[SovereignYieldQuote] = []
        us_yield: float | None = None
        us_date: str | None = None

        for country, sym in benchmarks:
            history = self.get_yield_history(maturity=sym, timeframe="D7", step="P1D")
            if history.data_points:
                latest = history.data_points[-1]
                if sym == "US10Y":
                    us_yield = latest.yield_percent
                    us_date = latest.date
                quotes.append(
                    SovereignYieldQuote(
                        country=country,
                        symbol=sym,
                        name=history.name,
                        yield_percent=latest.yield_percent,
                        spread_vs_us10y_bps=None,
                        date=latest.date,
                        timestamp=latest.timestamp,
                    )
                )

        if us_yield is not None:
            for q in quotes:
                if q.date != us_date:
                    continue
                if q.symbol != "US10Y":
                    q.spread_vs_us10y_bps = round((q.yield_percent - us_yield) * 100, 2)
                else:
                    q.spread_vs_us10y_bps = 0.0

        if not quotes:
            raise DataUnavailableError("No sovereign yield observations are available.")
        return GlobalSovereignYields(
            as_of_date=max(q.date for q in quotes),
            mixed_observation_dates=len({q.date for q in quotes}) > 1,
            missing_symbols=[symbol for _, symbol in benchmarks if symbol not in {q.symbol for q in quotes}],
            sovereigns=quotes,
        )
