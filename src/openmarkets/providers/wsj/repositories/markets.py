"""WSJ benchmark index and volatility observations."""

import logging
from datetime import datetime, timezone

from openmarkets.core.exceptions import DataUnavailableError, OpenMarketsException
from openmarkets.core.ports import BENCHMARKS
from openmarkets.core.provider import ProviderAdapter, provider_operation
from openmarkets.providers.wsj.client import decode_wsj_series, fetch_wsj_timeseries, resolve_wsj_key
from openmarkets.schemas.markets import GlobalIndexQuote, GlobalMarketSnapshot

logger = logging.getLogger(__name__)


class WSJMarketsRepository(ProviderAdapter):
    """Repository for global benchmark equity indices and volatility gauges from WSJ."""

    GLOBAL_INDICES = [(alias, region) for alias, _, region in BENCHMARKS]

    @provider_operation
    def get_global_indices(self) -> GlobalMarketSnapshot:
        """Retrieve latest snapshot of major global benchmark indices."""
        session = self.session
        quotes: list[GlobalIndexQuote] = []
        component_errors: dict[str, str] = {}
        as_of = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        for symbol, region in self.GLOBAL_INDICES:
            wsj_key, name, _, unit = resolve_wsj_key(symbol)
            try:
                raw = fetch_wsj_timeseries(
                    wsj_key=wsj_key,
                    step="P1D",
                    timeframe="D5",
                    datatypes=["Last"],
                    session=session,
                )
                ticks, dp = decode_wsj_series(raw, fields=("Last",))
                for ts, vals in reversed(list(zip(ticks, dp, strict=False))):
                    if vals and vals[0] is not None:
                        dt_str = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                        quotes.append(
                            GlobalIndexQuote(
                                symbol=symbol,
                                name=name,
                                region=region,
                                value=round(float(vals[0]), 2),
                                unit=unit,
                                date=dt_str,
                            )
                        )
                        break
            except OpenMarketsException as exc:
                component_errors[symbol] = type(exc).__name__
                logger.warning("Unable to retrieve WSJ index %s: %s", symbol, exc)
                continue

        if not quotes:
            raise DataUnavailableError("No global index observations are available.")
        return GlobalMarketSnapshot(
            as_of=as_of,
            indices=quotes,
            component_errors=component_errors,
            missing_symbols=[
                symbol for symbol, _ in self.GLOBAL_INDICES if symbol not in {quote.symbol for quote in quotes}
            ],
        )

    @provider_operation
    def get_volatility_vix(self) -> GlobalIndexQuote:
        """Retrieve the latest observed daily CBOE Volatility Index level."""
        session = self.session
        wsj_key, name, _, unit = resolve_wsj_key("VIX")
        raw = fetch_wsj_timeseries(
            wsj_key=wsj_key,
            step="P1D",
            timeframe="D5",
            datatypes=["Last"],
            session=session,
        )
        ticks, dp = decode_wsj_series(raw, fields=("Last",))
        for ts, vals in reversed(list(zip(ticks, dp, strict=False))):
            if vals and vals[0] is not None:
                dt_str = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                return GlobalIndexQuote(
                    symbol="VIX",
                    name=name,
                    region="US",
                    value=round(float(vals[0]), 2),
                    unit=unit,
                    date=dt_str,
                )

        raise DataUnavailableError("Could not retrieve VIX index from WSJ")
