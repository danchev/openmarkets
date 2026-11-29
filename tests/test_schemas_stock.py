from datetime import datetime, timezone

import pandas as pd
import pytest
from pydantic import ValidationError

from openmarkets.schemas.stock import CuratedStockInfo, StockDividends, StockInfo, StockInfo_v2


def test_curated_stock_info_preserves_legacy_model_identity_and_wire_names():
    assert StockInfo_v2 is CuratedStockInfo
    assert CuratedStockInfo.__name__ == "CuratedStockInfo"
    assert CuratedStockInfo.model_json_schema()["title"] == "StockInfo_v2"
    current = CuratedStockInfo(symbol="AAPL", shortName="Apple", currentPrice=100)
    legacy = StockInfo_v2.model_validate(current.model_dump(by_alias=True))
    assert legacy == current
    assert isinstance(current, StockInfo_v2)
    assert current.model_dump(by_alias=True)["shortName"] == "Apple"
    assert current.model_dump(by_alias=True)["currentPrice"] == 100


def test_stockinfo_timestamp_conversion():
    s = StockInfo(exDividendDate="1609459200")  # 2021-01-01T00:00:00Z
    assert isinstance(s.ex_dividend_date, datetime)

    s2 = StockInfo(exDividendDate=None)
    assert s2.ex_dividend_date is None

    dt = datetime.now(timezone.utc)
    s3 = StockInfo(exDividendDate=dt)
    assert s3.ex_dividend_date is dt

    with pytest.raises(ValidationError):
        StockInfo(exDividendDate="not-a-number")


def test_stockdividends_parse_date_with_timestamp():
    ts = pd.Timestamp("2020-01-01T00:00:00Z")
    d = StockDividends(Date=ts, Dividends=0.5)
    assert isinstance(d.date_, datetime)


def test_stockinfo_v2_ex_dividend_conversion():
    s = StockInfo_v2(exDividendDate="1609459200")
    assert isinstance(s.ex_dividend_date, datetime)

    s2 = StockInfo_v2(exDividendDate=None)
    assert s2.ex_dividend_date is None

    with pytest.raises(ValidationError):
        StockInfo_v2(exDividendDate="bad")
