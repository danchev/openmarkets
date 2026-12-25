"""Repository layer for sector and industry data operations.

Provides abstractions and implementations for fetching sector overviews,
industry information, top companies, and related sector/industry analytics.

Every method accepts a ``region`` (ISO 3166-1 alpha-2 country code, e.g.
"US", "GB", "DE", "JP") - yfinance defaults ``Sector``/``Industry`` to
"US" and accepts any code without validating it against a fixed list, so
this stays a plain string rather than an enum. Region scoping is only
observable upstream on the *_companies endpoints (confirmed: GB returns
distinct ``.L``-suffixed symbols). ``overview`` and ``research_reports``
return identical data regardless of region (confirmed against 'US' vs.
'GB' vs. even non-ISO garbage codes), and ``top_etfs``/``top_mutual_funds``
return empty for any non-US region (confirmed for 'GB') rather than
region-specific funds - both are upstream yfinance limitations, not bugs
in this wrapper.
"""

import yfinance as yf

from openmarkets.core.exceptions import DataUnavailableError
from openmarkets.core.provider import ProviderAdapter, dataframe_records, decode_model, require_mapping
from openmarkets.providers.yahoo.operation import yahoo_operation
from openmarkets.schemas.sector_industry import (
    SECTOR_INDUSTRY_MAPPING,
    IndustryOverview,
    IndustryResearchReportEntry,
    IndustryTopCompaniesEntry,
    IndustryTopGrowthCompaniesEntry,
    IndustryTopPerformingCompaniesEntry,
    SectorOverview,
    SectorTopCompaniesEntry,
    SectorTopETFsEntry,
    SectorTopMutualFundsEntry,
)

DEFAULT_REGION = "US"


class YFinanceSectorIndustryRepository(ProviderAdapter):
    """Repository for accessing sector and industry data from yfinance."""

    @yahoo_operation
    def get_sector_overview(self, sector: str, region: str = DEFAULT_REGION) -> SectorOverview:
        """Retrieve sector overview.

        Args:
            sector: Sector identifier.
            region: ISO 3166-1 alpha-2 country code. Accepted for a
                consistent signature; has no observable effect on this
                endpoint upstream (see module docstring).

        Returns:
            Sector overview data.

        Raises:
            DataUnavailableError: If the upstream fetch fails. yfinance hides
                the underlying exception by default and returns None instead,
                which would otherwise surface as an opaque TypeError here.
        """
        session = self.session
        sector_obj = yf.Sector(sector, session=session, region=region)
        data = sector_obj.overview
        if data is None:
            raise DataUnavailableError(f"No sector overview available for '{sector}'.")
        return decode_model(SectorOverview, data, "sector_industry SectorOverview")

    @yahoo_operation
    def get_sector_overview_for_ticker(self, ticker: str, region: str = DEFAULT_REGION) -> SectorOverview:
        """Retrieve sector overview for a given ticker.

        Args:
            ticker: Stock ticker symbol.
            region: ISO 3166-1 alpha-2 country code. Accepted for a
                consistent signature; has no observable effect on this
                endpoint upstream (delegates to get_sector_overview, which
                is region-invariant; see module docstring).

        Returns:
            Sector overview data.

        Raises:
            DataUnavailableError: If sector not found for ticker.
        """
        session = self.session
        stock = yf.Ticker(ticker, session=session)
        sector = require_mapping(stock.info, f"stock info for {ticker}").get("sectorKey")
        if sector is None:
            raise DataUnavailableError(f"Sector not found for ticker: {ticker}")
        return self.get_sector_overview(sector, region=region)

    @yahoo_operation
    def get_sector_top_companies(self, sector: str, region: str = DEFAULT_REGION) -> list[SectorTopCompaniesEntry]:
        """Retrieve top companies for a sector.

        Args:
            sector: Sector identifier.
            region: ISO 3166-1 alpha-2 country code scoping the sector data.

        Returns:
            List of sector top companies.
        """
        session = self.session
        sector_obj = yf.Sector(sector, session=session, region=region)
        data = sector_obj.top_companies
        if data is None:
            return []
        records = dataframe_records(data, "sector/industry company listings")
        return [
            decode_model(SectorTopCompaniesEntry, row, "sector_industry SectorTopCompaniesEntry") for row in records
        ]

    @yahoo_operation
    def get_sector_top_companies_for_ticker(
        self, ticker: str, region: str = DEFAULT_REGION
    ) -> list[SectorTopCompaniesEntry]:
        """Retrieve sector top companies for a given ticker.

        Args:
            ticker: Stock ticker symbol.
            region: ISO 3166-1 alpha-2 country code scoping the sector data.

        Returns:
            List of sector top companies.

        Raises:
            DataUnavailableError: If sector not found for ticker.
        """
        session = self.session
        stock = yf.Ticker(ticker, session=session)
        sector = require_mapping(stock.info, f"stock info for {ticker}").get("sectorKey")
        if sector is None:
            raise DataUnavailableError(f"Sector not found for ticker: {ticker}")
        return self.get_sector_top_companies(sector, region=region)

    @yahoo_operation
    def get_sector_top_etfs(self, sector: str, region: str = DEFAULT_REGION) -> list[SectorTopETFsEntry]:
        """Retrieve top ETFs for a sector.

        Args:
            sector: Sector identifier.
            region: ISO 3166-1 alpha-2 country code. Accepted for a
                consistent signature; any non-US region returns an empty
                list upstream rather than region-specific ETFs (see module
                docstring).

        Returns:
            List of sector top ETFs.
        """
        session = self.session
        sector_obj = yf.Sector(sector, session=session, region=region)
        data = sector_obj.top_etfs
        return [
            decode_model(SectorTopETFsEntry, {"symbol": k, "name": v}, "sector_industry SectorTopETFsEntry")
            for k, v in data.items()
        ]

    @yahoo_operation
    def get_sector_top_mutual_funds(self, sector: str, region: str = DEFAULT_REGION) -> list[SectorTopMutualFundsEntry]:
        """Retrieve top mutual funds for a sector.

        Args:
            sector: Sector identifier.
            region: ISO 3166-1 alpha-2 country code. Accepted for a
                consistent signature; any non-US region returns an empty
                list upstream rather than region-specific funds (see module
                docstring).

        Returns:
            List of sector top mutual funds.
        """
        session = self.session
        sector_obj = yf.Sector(sector, session=session, region=region)
        data = sector_obj.top_mutual_funds
        return [
            decode_model(
                SectorTopMutualFundsEntry, {"symbol": k, "name": v}, "sector_industry SectorTopMutualFundsEntry"
            )
            for k, v in data.items()
        ]

    def get_sector_industries(self, sector: str, region: str = DEFAULT_REGION) -> list[str]:
        """Retrieve industries within a sector.

        Args:
            sector: Sector identifier.
            region: Unused; the sector/industry mapping is not region-scoped
                upstream. Accepted for a consistent signature across this
                repository.

        Returns:
            List of industry names.
        """
        return list(SECTOR_INDUSTRY_MAPPING.get(sector, []))

    @yahoo_operation
    def get_sector_research_reports(
        self, sector: str, region: str = DEFAULT_REGION
    ) -> list[IndustryResearchReportEntry]:
        """Retrieve research reports for a sector.

        Args:
            sector: Sector identifier.
            region: ISO 3166-1 alpha-2 country code. Accepted for a
                consistent signature; has no observable effect on this
                endpoint upstream (see module docstring).

        Returns:
            List of research report entries.
        """
        session = self.session
        sector_obj = yf.Sector(sector, session=session, region=region)
        data = sector_obj.research_reports
        if not data:
            return []
        return [
            decode_model(IndustryResearchReportEntry, entry, "sector_industry IndustryResearchReportEntry")
            for entry in data
        ]

    @yahoo_operation
    def get_all_industries(self, sector: str | None = None, region: str = DEFAULT_REGION) -> list[str]:
        """Retrieve all industries, optionally filtered by sector.

        Args:
            sector: Optional sector filter.
            region: Unused; the sector/industry mapping is not region-scoped
                upstream. Accepted for a consistent signature across this
                repository.

        Returns:
            Sorted list of industry names.
        """
        if sector is not None:
            return sorted(SECTOR_INDUSTRY_MAPPING.get(sector, []))
        return sorted({industry for industries in SECTOR_INDUSTRY_MAPPING.values() for industry in industries})

    @yahoo_operation
    def get_industry_overview(self, industry: str, region: str = DEFAULT_REGION) -> IndustryOverview:
        """Retrieve industry overview.

        Args:
            industry: Industry identifier.
            region: ISO 3166-1 alpha-2 country code. Accepted for a
                consistent signature; has no observable effect on this
                endpoint upstream (see module docstring).

        Returns:
            Industry overview data.

        Raises:
            DataUnavailableError: If the upstream fetch fails. yfinance hides
                the underlying exception by default and returns None instead,
                which would otherwise surface as an opaque TypeError here.
        """
        session = self.session
        industry_obj = yf.Industry(industry, session=session, region=region)
        data = industry_obj.overview
        if data is None:
            raise DataUnavailableError(f"No industry overview available for '{industry}'.")
        return decode_model(IndustryOverview, data, "sector_industry IndustryOverview")

    @yahoo_operation
    def get_industry_top_companies(
        self, industry: str, region: str = DEFAULT_REGION
    ) -> list[IndustryTopCompaniesEntry]:
        """Retrieve top companies for an industry.

        Args:
            industry: Industry identifier.
            region: ISO 3166-1 alpha-2 country code scoping the industry data.

        Returns:
            List of industry top companies.
        """
        session = self.session
        industry_obj = yf.Industry(industry, session=session, region=region)
        data = industry_obj.top_companies
        if data is None:
            return []
        records = dataframe_records(data, "sector/industry company listings")
        return [
            decode_model(IndustryTopCompaniesEntry, row, "sector_industry IndustryTopCompaniesEntry") for row in records
        ]

    @yahoo_operation
    def get_industry_top_growth_companies(
        self, industry: str, region: str = DEFAULT_REGION
    ) -> list[IndustryTopGrowthCompaniesEntry]:
        """Retrieve top growth companies for an industry.

        Args:
            industry: Industry identifier.
            region: ISO 3166-1 alpha-2 country code scoping the industry data.

        Returns:
            List of industry top growth companies.
        """
        session = self.session
        industry_obj = yf.Industry(industry, session=session, region=region)
        data = industry_obj.top_growth_companies
        if data is None:
            return []
        records = dataframe_records(data, "sector/industry company listings")
        return [
            decode_model(IndustryTopGrowthCompaniesEntry, row, "sector_industry IndustryTopGrowthCompaniesEntry")
            for row in records
        ]

    @yahoo_operation
    def get_industry_top_performing_companies(
        self, industry: str, region: str = DEFAULT_REGION
    ) -> list[IndustryTopPerformingCompaniesEntry]:
        """Retrieve top performing companies for an industry.

        Args:
            industry: Industry identifier.
            region: ISO 3166-1 alpha-2 country code scoping the industry data.

        Returns:
            List of industry top performing companies.
        """
        session = self.session
        industry_obj = yf.Industry(industry, session=session, region=region)
        data = industry_obj.top_performing_companies
        if data is None:
            return []
        records = dataframe_records(data, "sector/industry company listings")
        return [
            decode_model(
                IndustryTopPerformingCompaniesEntry, row, "sector_industry IndustryTopPerformingCompaniesEntry"
            )
            for row in records
        ]
