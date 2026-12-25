"""Precise provider failures without hiding defects in internal computation."""

from types import SimpleNamespace

import pandas as pd
import pytest
from pydantic import AliasChoices, AliasPath, BaseModel, ConfigDict, Field, ValidationError, field_validator

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.provider import decode_model, provider_model, provider_operation
from openmarkets.providers.wsj.repositories.commodities import WSJCommoditiesRepository
from openmarkets.providers.wsj.repositories.forex import WSJForexRepository
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.providers.yahoo.repositories.financials import YFinanceFinancialsRepository
from openmarkets.providers.yahoo.repositories.stock import YFinanceStockRepository
from openmarkets.repositories.technical_analysis import YFinanceTechnicalAnalysisRepository
from openmarkets.schemas.commodities import CommodityHistory
from openmarkets.schemas.forex import ForexHistory


@pytest.mark.parametrize("decorate", [provider_operation, yahoo_operation])
@pytest.mark.parametrize("error_type", [KeyError, IndexError, AttributeError, TypeError])
def test_operation_boundaries_preserve_programming_errors(decorate, error_type):
    defect = error_type("internal computation defect")

    @decorate
    def calculation():
        raise defect

    with pytest.raises(error_type) as caught:
        calculation()
    assert caught.value is defect
    assert caught.value.__cause__ is None


class Observation(BaseModel):
    price: float


@pytest.mark.parametrize(
    "field_options,payload",
    [
        ({"alias": "lastPrice"}, {"lastPrice": 12.5}),
        ({"validation_alias": AliasChoices("lastPrice", "close")}, {"close": 12.5}),
        ({"validation_alias": AliasPath("quote", "lastPrice")}, {"quote": {"lastPrice": 12.5}}),
        ({"alias": "lastPrice"}, {"price": 12.5}),
    ],
)
def test_singleton_recognition_follows_the_models_alias_policy(field_options, payload):
    class Quote(BaseModel):
        model_config = ConfigDict(populate_by_name=True)
        price: float | None = Field(None, **field_options)

    assert provider_model(Quote, payload, "quote").price == 12.5


def test_a_field_name_ignored_by_validation_does_not_establish_a_known_shape():
    class Quote(BaseModel):
        price: float | None = Field(None, alias="lastPrice")

    with pytest.raises(ProviderContractError, match="none of the expected"):
        provider_model(Quote, {"price": 12.5}, "quote")


@pytest.mark.parametrize("price", [None, 0])
def test_singletons_preserve_explicit_null_and_zero_values(price):
    class Quote(BaseModel):
        price: float | None = None

    assert provider_model(Quote, {"price": price, "provider_added_field": 1}, "quote").price == price


@pytest.mark.parametrize("decorate", [provider_operation, yahoo_operation])
def test_computed_model_validation_is_not_an_upstream_contract_failure(decorate):
    @decorate
    def calculation():
        return Observation(price="internal output defect")

    with pytest.raises(ValidationError):
        calculation()


def test_decode_translates_schema_errors_with_their_original_cause():
    with pytest.raises(ProviderContractError, match="quote response") as caught:
        decode_model(Observation, {"price": "not a price"}, "quote response")
    assert isinstance(caught.value.__cause__, ValidationError)


def test_decode_preserves_programming_errors_in_validators():
    class BrokenModel(BaseModel):
        price: float

        @field_validator("price")
        @classmethod
        def broken_calculation(cls, value):
            raise TypeError("validator defect")

    with pytest.raises(TypeError, match="validator defect"):
        decode_model(BrokenModel, {"price": 10}, "quote response")


def test_decode_accepts_yahoo_style_lazy_dict_without_requiring_mapping_subclass():
    class LazyQuote:
        def keys(self):
            return ["price"]

        def __getitem__(self, key):
            assert key == "price"
            return 12.5

    assert decode_model(Observation, LazyQuote(), "lazy quote").price == 12.5


def test_decode_reports_malformed_lazy_mapping_at_expansion_boundary():
    class BrokenQuote:
        def keys(self):
            return ["price"]

        def __getitem__(self, key):
            raise KeyError(key)

    with pytest.raises(ProviderContractError, match="malformed upstream mapping") as caught:
        decode_model(Observation, BrokenQuote(), "lazy quote")
    assert isinstance(caught.value.__cause__, KeyError)


def test_valid_requests_without_quotes_have_consistent_domain_errors(monkeypatch):
    forex = WSJForexRepository()
    commodity = WSJCommoditiesRepository()
    monkeypatch.setattr(
        forex, "get_forex_history", lambda **kw: ForexHistory(pair="EURUSD", name="Euro / Dollar", data_points=[])
    )
    monkeypatch.setattr(
        commodity,
        "get_commodity_history",
        lambda **kw: CommodityHistory(symbol="GOLD", name="Gold", exchange="COMEX", unit="USD/oz", data_points=[]),
    )
    for operation, symbol in ((forex.get_forex_quote, "EURUSD"), (commodity.get_commodity_quote, "GOLD")):
        with pytest.raises(DataUnavailableError):
            operation(symbol)
    with pytest.raises(ValueError, match="two three-letter"):
        WSJForexRepository().get_forex_history("INVALID")


@pytest.mark.parametrize("history", [{"Close": [100]}, pd.DataFrame({"unexpected": [100]})])
def test_malformed_technical_history_fails_at_the_data_boundary(monkeypatch, history):
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(history=lambda **kw: history))
    with pytest.raises(ProviderContractError):
        YFinanceTechnicalAnalysisRepository().get_volatility_metrics("AAPL")


def test_malformed_financial_calendar_is_classified_at_model_decoding(monkeypatch):
    monkeypatch.setattr(
        "yfinance.Ticker", lambda *a, **kw: SimpleNamespace(get_calendar=lambda: {"Dividend Date": "bad"})
    )
    with pytest.raises(ProviderContractError):
        YFinanceFinancialsRepository().get_financial_calendar("AAPL")


def test_malformed_stock_history_is_not_an_unclassified_attribute_error(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(history=lambda **kw: {"Close": [100]}))
    with pytest.raises(ProviderContractError, match="DataFrame"):
        YFinanceStockRepository().get_history("AAPL")


def test_named_financial_fields_are_decoded_before_returning_a_domain_model(monkeypatch):
    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(info={"totalRevenue": "bad revenue"}))
    with pytest.raises(ProviderContractError, match="CuratedFinancialSummary"):
        YFinanceFinancialsRepository().get_curated_financials("AAPL")


def test_raw_option_dates_are_classified_as_provider_data(monkeypatch):
    from openmarkets.providers.yahoo.repositories.options import YFinanceOptionsRepository

    monkeypatch.setattr("yfinance.Ticker", lambda *a, **kw: SimpleNamespace(options=["not a date"]))
    with pytest.raises(ProviderContractError, match="OptionExpirationDate"):
        YFinanceOptionsRepository().get_option_expiration_dates("AAPL")
