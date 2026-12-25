"""All history projections share explicit Yahoo request policy."""

from unittest.mock import Mock

import pandas as pd
import pytest

from openmarkets.core.runtime import ProviderRuntime
from openmarkets.providers.yahoo.repositories.crypto import YFinanceCryptoRepository
from openmarkets.providers.yahoo.repositories.history import YahooHistoryRepository
from openmarkets.providers.yahoo.repositories.portfolio import QuantPortfolioRepository
from openmarkets.providers.yahoo.repositories.stock import YFinanceStockRepository


@pytest.mark.parametrize("date_label,interval", [("Date", "1d"), ("Datetime", "1m")])
@pytest.mark.parametrize("consumer", ["stock", "crypto", "portfolio", "neutral"])
def test_history_consumers_preserve_dates_and_share_explicit_policy(monkeypatch, consumer, date_label, interval):
    frame = pd.DataFrame(
        {"Open": [100.0], "High": [110.0], "Low": [90.0], "Close": [105.0], "Volume": [1000]},
        index=pd.DatetimeIndex(["2024-01-02T10:00:00Z"], name=date_label),
    )
    original = frame.copy(deep=True)
    ticker = Mock()
    ticker.history.return_value = frame
    factory = Mock(return_value=ticker)
    monkeypatch.setattr("yfinance.Ticker", factory)
    session = Mock()
    if consumer == "stock":
        result = YFinanceStockRepository(session=session).get_history("AAPL", interval=interval)
        assert result[0].date == frame.index[0]
    elif consumer == "crypto":
        result = YFinanceCryptoRepository(session=session).get_crypto_history("BTC", interval=interval)
        assert result[0].date == frame.index[0]
    elif consumer == "portfolio":
        result = QuantPortfolioRepository(session=session)._fetch_price_history(["AAPL"], session=session)
        pd.testing.assert_series_equal(result["AAPL"], frame["Close"], check_names=False)
    else:
        result = YahooHistoryRepository(session=session).get_history("AAPL", interval=interval)
        assert result.data_points[0].date == frame.index[0]
    factory.assert_called_once_with("BTC-USD" if consumer == "crypto" else "AAPL", session=session)
    ticker.history.assert_called_once_with(
        period="1y",
        interval="1d" if consumer == "portfolio" else interval,
        prepost=False,
        auto_adjust=consumer != "neutral",
        raise_errors=True,
        keepna=consumer in {"portfolio", "neutral"},
    )
    pd.testing.assert_frame_equal(frame, original)


@pytest.mark.parametrize("symbols", [["AAPL"], ["AAPL", "MSFT"]])
def test_runtime_timeout_reaches_single_and_batch_history_requests(monkeypatch, symbols):
    frame = pd.DataFrame({"Close": [100.0, 110.0, 120.0]}, index=pd.date_range("2024-01-01", periods=3))
    history_call = Mock(return_value=frame)
    monkeypatch.setattr("yfinance.Ticker", Mock(return_value=Mock(history=history_call)))
    download = Mock(return_value=pd.concat({"Close": pd.DataFrame({s: frame.Close for s in symbols})}, axis=1))
    monkeypatch.setattr("yfinance.download", download)
    runtime = ProviderRuntime(timeout=0.75, session=Mock())
    try:
        QuantPortfolioRepository(runtime=runtime)._fetch_price_history(symbols, session=runtime.session)
        request = history_call if len(symbols) == 1 else download
        assert request.call_args.kwargs["timeout"] == 0.75
        (download if len(symbols) == 1 else history_call).assert_not_called()
    finally:
        runtime.close()


def test_sentiment_preserves_seven_calendar_days_and_shared_request_policy(monkeypatch):
    frame = pd.DataFrame({"Close": [100.0, 110.0, 105.0]})
    history_call = Mock(return_value=frame)
    ticker = Mock(return_value=Mock(history=history_call))
    monkeypatch.setattr("yfinance.Ticker", ticker)
    session = Mock()
    runtime = ProviderRuntime(timeout=0.75, session=session)
    try:
        result = YFinanceCryptoRepository(runtime=runtime).get_crypto_fear_greed_proxy(["BTC"])
        assert result.average_weekly_change == 5
        assert result.crypto_data[0].daily_change_percent == pytest.approx(-50 / 11)
        ticker.assert_called_once_with("BTC-USD", session=session)
        history_call.assert_called_once_with(
            period="7d",
            interval="1d",
            prepost=False,
            auto_adjust=True,
            raise_errors=True,
            keepna=False,
            timeout=0.75,
        )
    finally:
        runtime.close()


@pytest.mark.parametrize("period", ["0d", "-7d", "7", "7D", "1.5d", "bad"])
def test_invalid_internal_durations_fail_before_provider_io(monkeypatch, period):
    ticker = Mock()
    monkeypatch.setattr("yfinance.Ticker", ticker)
    with pytest.raises(ValueError, match="Invalid period"):
        YahooHistoryRepository(session=Mock()).get_frame("BTC-USD", period)
    ticker.assert_not_called()
