"""Options repository.

Provides access to option chains, contracts, and analytics using yfinance.
"""

import math
from datetime import date, datetime
from typing import Protocol

import yfinance as yf

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.provider import ProviderAdapter, decode_model
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.schemas.options import (
    CallOption,
    OptionContractChain,
    OptionExpirationDate,
    OptionsByMoneyness,
    OptionsSkew,
    OptionsVolumeAnalysis,
    OptionUnderlying,
    OptionVolumeCoverage,
    PriceRange,
    PutOption,
    SkewPoint,
)


class OptionsRepository(Protocol):
    """Structural type for options data access.

    See ``StockRepository`` in ``repositories.stock`` for why a Protocol is
    used here rather than the ``IOptionsRepository`` ABC that was removed.
    """

    def get_option_expiration_dates(self, ticker: str) -> list[OptionExpirationDate]: ...

    def get_option_chain(self, ticker: str, expiration: date | None = None) -> OptionContractChain: ...

    def get_call_options(self, ticker: str, expiration: date | None = None) -> list[CallOption] | None: ...

    def get_put_options(self, ticker: str, expiration: date | None = None) -> list[PutOption] | None: ...

    def get_options_volume_analysis(self, ticker: str, expiration_date: str | None = None) -> OptionsVolumeAnalysis: ...

    def get_options_by_moneyness(
        self,
        ticker: str,
        expiration_date: str | None = None,
        moneyness_range: float = 0.1,
    ) -> OptionsByMoneyness: ...

    def get_options_skew(self, ticker: str, expiration_date: str | None = None) -> OptionsSkew: ...


def _format_expiration(expiration: date | datetime | str | None) -> str | None:
    if expiration is None:
        return None
    if isinstance(expiration, (date, datetime)):
        return expiration.strftime("%Y-%m-%d")
    return str(expiration).split(" ")[0]


class YFinanceOptionsRepository(ProviderAdapter):
    """YFinance-based implementation of options repository."""

    @yahoo_operation
    def get_option_expiration_dates(self, ticker: str) -> list[OptionExpirationDate]:
        """Retrieve all available option expiration dates for a ticker.

        Args:
            ticker: Stock ticker symbol.

        Returns:
            List of option expiration dates.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        options = ticker_obj.options
        return [decode_model(OptionExpirationDate, {"date": dt}, "options OptionExpirationDate") for dt in options]

    @yahoo_operation
    def get_option_chain(self, ticker: str, expiration: date | None = None) -> OptionContractChain:
        """Retrieve the full option contract chain for a ticker and expiration date.

        Args:
            ticker: Stock ticker symbol.
            expiration: Option expiration date. Uses nearest if None.

        Returns:
            Option contract chain containing calls and puts.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        expiration_str = _format_expiration(expiration)
        option_chain = ticker_obj.option_chain(date=expiration_str)
        calls = option_chain.calls
        puts = option_chain.puts

        call_objs = None
        if not calls.empty:
            call_objs = [decode_model(CallOption, row, "options CallOption") for row in calls.to_dict(orient="records")]

        put_objs = None
        if not puts.empty:
            put_objs = [decode_model(PutOption, row, "options PutOption") for row in puts.to_dict(orient="records")]

        underlying = decode_model(OptionUnderlying, getattr(option_chain, "underlying", {}), "options OptionUnderlying")
        return OptionContractChain(calls=call_objs, puts=put_objs, underlying=underlying)

    @yahoo_operation
    def get_call_options(self, ticker: str, expiration: date | None = None) -> list[CallOption] | None:
        """Retrieve all call options for a ticker and expiration date.

        Args:
            ticker: Stock ticker symbol.
            expiration: Option expiration date. Uses nearest if None.

        Returns:
            List of call options or None if unavailable.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        expiration_str = _format_expiration(expiration)
        option_chain = ticker_obj.option_chain(expiration_str)
        calls = option_chain.calls
        if calls.empty:
            return None
        return [decode_model(CallOption, row, "options CallOption") for row in calls.to_dict(orient="records")]

    @yahoo_operation
    def get_put_options(self, ticker: str, expiration: date | None = None) -> list[PutOption] | None:
        """Retrieve all put options for a ticker and expiration date.

        Args:
            ticker: Stock ticker symbol.
            expiration: Option expiration date. Uses nearest if None.

        Returns:
            List of put options or None if unavailable.
        """
        session = self.session
        ticker_obj = yf.Ticker(ticker, session=session)
        expiration_str = _format_expiration(expiration)
        option_chain = ticker_obj.option_chain(expiration_str)
        puts = option_chain.puts
        if puts.empty:
            return None
        return [decode_model(PutOption, row, "options PutOption") for row in puts.to_dict(orient="records")]

    @yahoo_operation
    def get_options_volume_analysis(self, ticker: str, expiration_date: str | None = None) -> OptionsVolumeAnalysis:
        """Analyze option volumes and open interest for a ticker and expiration date.

        Returns total call/put volume, open interest, and put/call ratios.
        """
        session = self.session
        stock = yf.Ticker(ticker, session=session)
        option_chain = self._get_option_chain_for_expiration(stock, expiration_date)
        if option_chain is None:
            raise DataUnavailableError(f"No options data available for {ticker}.")
        calls = option_chain.calls
        puts = option_chain.puts
        call_volume = self._get_column_sum(calls, "volume")
        put_volume = self._get_column_sum(puts, "volume")
        return OptionsVolumeAnalysis(
            total_call_volume=call_volume,
            total_put_volume=put_volume,
            call_volume_coverage=self._volume_coverage(calls),
            put_volume_coverage=self._volume_coverage(puts),
            total_call_open_interest=self._get_column_sum(calls, "openInterest"),
            total_put_open_interest=self._get_column_sum(puts, "openInterest"),
            put_call_ratio_volume=self._safe_ratio(put_volume, call_volume),
            put_call_ratio_oi=self._safe_ratio(
                self._get_column_sum(puts, "openInterest"),
                self._get_column_sum(calls, "openInterest"),
            ),
        )

    @yahoo_operation
    def get_options_by_moneyness(
        self,
        ticker: str,
        expiration_date: str | None = None,
        moneyness_range: float = 0.1,
    ) -> OptionsByMoneyness:
        """Get options filtered by moneyness for a ticker and expiration date."""
        session = self.session
        if not math.isfinite(moneyness_range) or not 0 <= moneyness_range <= 1:
            raise ValueError("moneyness_range must be a finite number between 0 and 1")
        stock = yf.Ticker(ticker, session=session)
        current_price = stock.info.get("currentPrice")
        if not isinstance(current_price, (int, float)) or not math.isfinite(current_price) or current_price <= 0:
            raise DataUnavailableError(f"Could not get current stock price for {ticker}.")
        option_chain = self._get_option_chain_for_expiration(stock, expiration_date)
        if option_chain is None:
            raise DataUnavailableError(f"No options data available for {ticker}.")
        price_min = current_price * (1 - moneyness_range)
        price_max = current_price * (1 + moneyness_range)
        calls = option_chain.calls
        puts = option_chain.puts
        for side, contracts in (("calls", calls), ("puts", puts)):
            if "strike" not in contracts.columns:
                raise ProviderContractError(f"Missing 'strike' in {side} options data for {ticker}.")
        filtered_calls = calls[(calls["strike"] >= price_min) & (calls["strike"] <= price_max)]
        filtered_puts = puts[(puts["strike"] >= price_min) & (puts["strike"] <= price_max)]
        return OptionsByMoneyness(
            current_price=current_price,
            price_range=PriceRange(min=price_min, max=price_max),
            calls=filtered_calls.to_dict("records"),
            puts=filtered_puts.to_dict("records"),
        )

    @yahoo_operation
    def get_options_skew(self, ticker: str, expiration_date: str | None = None) -> OptionsSkew:
        """Get options skew (implied volatility by strike) for a ticker and expiration date."""
        session = self.session
        stock = yf.Ticker(ticker, session=session)
        option_chain = self._get_option_chain_for_expiration(stock, expiration_date)

        if option_chain is None or (option_chain.calls.empty and option_chain.puts.empty):
            raise DataUnavailableError(f"No options data available for {ticker} on {expiration_date}.")

        call_skew = self._extract_skew(option_chain.calls)
        put_skew = self._extract_skew(option_chain.puts)

        if call_skew is None and put_skew is None:
            raise DataUnavailableError(f"Missing 'strike' or 'impliedVolatility' in options data for {ticker}.")

        # Report a malformed side without discarding the side that is usable.
        unavailable = [side for side, skew in (("calls", call_skew), ("puts", put_skew)) if skew is None]
        warning = (
            f"Missing 'strike' or 'impliedVolatility' in {' and '.join(unavailable)} options data."
            if unavailable
            else None
        )
        return OptionsSkew(
            call_skew=[decode_model(SkewPoint, point, "options SkewPoint") for point in (call_skew or [])],
            put_skew=[decode_model(SkewPoint, point, "options SkewPoint") for point in (put_skew or [])],
            warning=warning,
        )

    def _extract_skew(self, contracts) -> list[dict] | None:
        """Extract implied volatility and its available quote context.

        Args:
            contracts: DataFrame of either call or put contracts.

        Returns:
            A list of skew records, an empty list when
            there are no contracts, or None when the required columns are
            absent.
        """
        if contracts.empty:
            return []
        if "strike" not in contracts.columns or "impliedVolatility" not in contracts.columns:
            return None
        fields = [
            "strike",
            "impliedVolatility",
            "contractSymbol",
            "bid",
            "ask",
            "volume",
            "openInterest",
            "lastTradeDate",
        ]
        frame = contracts[contracts.columns.intersection(fields)].astype(object)
        return frame.where(frame.notna(), None).to_dict("records")

    def _get_option_chain_for_expiration(self, stock, expiration_date: str | None):
        """Helper to get option chain for a given expiration date or first available."""
        if expiration_date:
            return stock.option_chain(expiration_date)
        expirations = getattr(stock, "options", None)
        return stock.option_chain(expirations[0]) if expirations else None

    def _safe_ratio(self, numerator: float, denominator: float) -> float | None:
        """Safely compute ratio, returning None if denominator is zero."""
        if denominator == 0:
            return None
        return numerator / denominator

    def _get_column_sum(self, dataframe, column_name: str) -> float:
        """Get a finite numeric column sum."""
        if dataframe.empty:
            return 0.0
        if column_name not in dataframe.columns:
            raise ProviderContractError(f"Missing required options column '{column_name}'.")
        result = float(dataframe[column_name].sum())
        if not math.isfinite(result):
            raise ProviderContractError(f"Options column '{column_name}' produced a non-finite sum.")
        return result

    def _volume_coverage(self, contracts) -> OptionVolumeCoverage:
        return OptionVolumeCoverage(
            total_contracts=len(contracts),
            contracts_with_volume=int(contracts["volume"].count()) if len(contracts) else 0,
        )
