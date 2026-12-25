def test_stock_service_delegates_to_repository(stock_service, stock_repository_spy):
    ticker = "A"

    assert stock_service.get_fast_info(ticker) == {"symbol": ticker}
    assert stock_service.get_info(ticker) == {"symbol": ticker}
    assert stock_service.get_curated_info(ticker) == {"symbol": ticker}
    assert stock_service.get_dividends(ticker) == []
    assert stock_service.get_financial_summary(ticker) == {}
    assert stock_service.get_risk_metrics(ticker) == {}
    assert stock_service.get_dividend_summary(ticker) == {}
    assert stock_service.get_price_target(ticker) == {}
    assert stock_service.get_extended_financial_summary(ticker) == {}
    assert stock_service.get_quick_technical_indicators(ticker) == {}
    assert stock_service.get_splits(ticker) == []
    assert stock_service.get_corporate_actions(ticker) == []
    assert stock_service.get_news(ticker) == []
    assert stock_service.get_valuation_history(ticker) == []

    assert stock_repository_spy.calls == [
        ("get_fast_info", ticker),
        ("get_info", ticker),
        ("get_curated_info", ticker),
        ("get_dividends", ticker),
        ("get_financial_summary", ticker),
        ("get_risk_metrics", ticker),
        ("get_dividend_summary", ticker),
        ("get_price_target", ticker),
        ("get_extended_financial_summary", ticker),
        ("get_quick_technical_indicators", ticker),
        ("get_splits", ticker),
        ("get_corporate_actions", ticker),
        ("get_news", ticker),
        ("get_valuation_history", ticker, "quarterly", 5),
    ]


def test_get_info_with_fields_filtering(monkeypatch):
    from unittest.mock import Mock

    from openmarkets.providers.yahoo.services.stock import StockService
    from openmarkets.schemas.stock import StockInfo

    repo_mock = Mock()
    repo_mock.get_info.return_value = StockInfo(
        symbol="AAPL",
        shortName="Apple Inc.",
        longName="Apple Inc.",
        currency="USD",
    )

    service = StockService(repository=repo_mock)
    filtered = service.get_info("AAPL", fields=["symbol", "currency"])
    assert filtered == {"symbol": "AAPL", "currency": "USD"}


def test_stock_history_routes_options_to_the_shared_repository():
    from unittest.mock import Mock

    from openmarkets.services.history import PriceHistoryService

    router = Mock()
    service = PriceHistoryService(history_repository=router)
    assert (
        service.get_history("TSLA", period="5d", interval="5m", source="wsj", extended_hours=True)
        is router.get_history.return_value
    )
    router.get_history.assert_called_once_with("TSLA", "5d", "5m", source="wsj", extended_hours=True, adjusted=False)
