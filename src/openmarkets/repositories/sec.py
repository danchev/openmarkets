"""Repository layer for SEC EDGAR regulatory filings and XBRL disclosures."""

from typing import Protocol

from openmarkets.core.exceptions import ProviderContractError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation
from openmarkets.core.sec import (
    SECConceptData,
    build_sec_doc_url,
    decode_sec_concept,
    decode_sec_gaap_facts,
    fetch_sec_company_facts,
    fetch_sec_concept,
    fetch_sec_submissions,
    resolve_cik,
    search_sec_entities,
)
from openmarkets.schemas.sec import (
    SECAddress,
    SECCIKLookupResult,
    SECCompanyProfile,
    SECFilingItem,
    SECXBRLCompanyFactsSummary,
    SECXBRLConceptTimeseries,
    SECXBRLFactObservation,
)

# Common GAAP concept aliases to support intuitive financial analysis queries
GAAP_CONCEPT_ALIASES: dict[str, list[str]] = {
    "REVENUES": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ],
    "NET_INCOME": [
        "NetIncomeLoss",
        "ProfitLoss",
    ],
    "GROSS_PROFIT": [
        "GrossProfit",
    ],
    "OPERATING_INCOME": [
        "OperatingIncomeLoss",
    ],
    "ASSETS": [
        "Assets",
    ],
    "LIABILITIES": [
        "Liabilities",
    ],
    "STOCKHOLDERS_EQUITY": ["StockholdersEquity"],
    "CASH": [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
    ],
    "EPS": [
        "EarningsPerShareDiluted",
        "EarningsPerShareBasic",
    ],
}


def _concept_series(concept: SECConceptData) -> tuple[str, list[SECXBRLFactObservation]]:
    """Select the same reported unit for alias ranking and the returned series."""
    unit = "USD" if "USD" in concept.units else next(iter(concept.units), "USD")
    return unit, concept.units.get(unit, [])


class SECRepository(Protocol):
    """Protocol defining the SEC EDGAR repository interface."""

    def get_company_profile(self, ticker: str) -> SECCompanyProfile: ...

    def get_recent_filings(
        self,
        ticker: str,
        form_type: str | None = None,
        limit: int = 20,
    ) -> list[SECFilingItem]: ...

    def get_10k_annual_filings(self, ticker: str, limit: int = 5) -> list[SECFilingItem]: ...

    def get_10q_quarterly_filings(self, ticker: str, limit: int = 8) -> list[SECFilingItem]: ...

    def get_8k_material_events(self, ticker: str, limit: int = 10) -> list[SECFilingItem]: ...

    def get_insider_form4_filings(self, ticker: str, limit: int = 15) -> list[SECFilingItem]: ...

    def get_xbrl_facts_summary(self, ticker: str) -> SECXBRLCompanyFactsSummary: ...

    def get_xbrl_concept_timeseries(
        self,
        ticker: str,
        concept: str = "REVENUES",
        limit: int = 20,
    ) -> SECXBRLConceptTimeseries: ...

    def search_cik(self, query: str, limit: int = 10) -> list[SECCIKLookupResult]: ...


class SECEDGARRepository(ProviderAdapter):
    """Concrete repository implementing SEC EDGAR data access."""

    @provider_operation
    def get_company_profile(self, ticker: str) -> SECCompanyProfile:
        """Fetch official SEC corporate registrant profile."""
        session = self.session
        cik, _ = resolve_cik(ticker, session=session)
        sub = fetch_sec_submissions(cik, session=session)

        # Parse addresses
        biz_addr_data = sub.get("addresses", {}).get("business", {})
        biz_addr = (
            decode_model(
                SECAddress,
                {
                    "street1": biz_addr_data.get("street1"),
                    "street2": biz_addr_data.get("street2"),
                    "city": biz_addr_data.get("city"),
                    "state_or_country": biz_addr_data.get("stateOrCountryDescription")
                    or biz_addr_data.get("stateOrCountry"),
                    "zip_code": biz_addr_data.get("zipCode"),
                },
                "sec SECAddress",
            )
            if biz_addr_data
            else None
        )

        mail_addr_data = sub.get("addresses", {}).get("mailing", {})
        mail_addr = (
            decode_model(
                SECAddress,
                {
                    "street1": mail_addr_data.get("street1"),
                    "street2": mail_addr_data.get("street2"),
                    "city": mail_addr_data.get("city"),
                    "state_or_country": mail_addr_data.get("stateOrCountryDescription")
                    or mail_addr_data.get("stateOrCountry"),
                    "zip_code": mail_addr_data.get("zipCode"),
                },
                "sec SECAddress",
            )
            if mail_addr_data
            else None
        )

        return decode_model(
            SECCompanyProfile,
            {
                "ticker": ticker.upper(),
                "cik": cik,
                "name": sub.get("name", ticker),
                "sic": sub.get("sic"),
                "sic_description": sub.get("sicDescription"),
                "fiscal_year_end": sub.get("fiscalYearEnd"),
                "state_of_incorporation": sub.get("stateOfIncorporationDescription") or sub.get("stateOfIncorporation"),
                "business_address": biz_addr,
                "mailing_address": mail_addr,
                "phone": sub.get("phone"),
                "website": sub.get("website"),
                "investor_website": sub.get("investorWebsite"),
            },
            "sec SECCompanyProfile",
        )

    @provider_operation
    def get_recent_filings(
        self,
        ticker: str,
        form_type: str | None = None,
        limit: int = 20,
    ) -> list[SECFilingItem]:
        """Fetch recent filings submitted by a company, optionally filtered by Form type."""
        session = self.session
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        cik, _ = resolve_cik(ticker, session=session)
        sub = fetch_sec_submissions(cik, session=session)
        recent = sub.get("filings", {}).get("recent", {})

        forms = recent.get("form", [])
        filing_dates = recent.get("filingDate", [])
        report_dates = recent.get("reportDate", [])
        accession_numbers = recent.get("accessionNumber", [])
        primary_docs = recent.get("primaryDocument", [])
        primary_doc_descs = recent.get("primaryDocDescription", [])
        is_xbrl_list = recent.get("isXBRL", [])

        required_arrays = {
            "form": forms,
            "filingDate": filing_dates,
            "accessionNumber": accession_numbers,
            "primaryDocument": primary_docs,
        }
        if any(not isinstance(values, list) for values in required_arrays.values()):
            raise ProviderContractError("SEC recent filings fields must be arrays.")
        required_lengths = {name: len(values) for name, values in required_arrays.items()}
        if len(set(required_lengths.values())) > 1:
            raise ProviderContractError(f"SEC recent filings arrays have inconsistent lengths: {required_lengths}")

        target_form = form_type.strip().upper() if form_type else None

        filings: list[SECFilingItem] = []
        for i in range(len(forms)):
            current_form = str(forms[i]).strip().upper()
            if target_form and current_form != target_form:
                continue

            acc_num = str(accession_numbers[i])
            prim_doc = str(primary_docs[i])
            doc_url = build_sec_doc_url(cik, acc_num, prim_doc)

            is_xb = bool(is_xbrl_list[i]) if i < len(is_xbrl_list) and is_xbrl_list[i] is not None else False
            rep_date = report_dates[i] if i < len(report_dates) and report_dates[i] else None
            doc_desc = primary_doc_descs[i] if i < len(primary_doc_descs) and primary_doc_descs[i] else None

            filings.append(
                decode_model(
                    SECFilingItem,
                    {
                        "form": forms[i],
                        "filing_date": filing_dates[i],
                        "report_date": rep_date,
                        "accession_number": acc_num,
                        "primary_document": prim_doc,
                        "primary_doc_description": doc_desc,
                        "is_xbrl": is_xb,
                        "document_url": doc_url,
                    },
                    "sec SECFilingItem",
                )
            )
            if len(filings) >= limit:
                break

        return filings

    @provider_operation
    def get_10k_annual_filings(self, ticker: str, limit: int = 5) -> list[SECFilingItem]:
        """Retrieve recent Form 10-K annual report filings."""
        return self.get_recent_filings(ticker=ticker, form_type="10-K", limit=limit)

    @provider_operation
    def get_10q_quarterly_filings(self, ticker: str, limit: int = 8) -> list[SECFilingItem]:
        """Retrieve recent Form 10-Q quarterly report filings."""
        return self.get_recent_filings(ticker=ticker, form_type="10-Q", limit=limit)

    @provider_operation
    def get_8k_material_events(self, ticker: str, limit: int = 10) -> list[SECFilingItem]:
        """Retrieve recent Form 8-K current report material events."""
        return self.get_recent_filings(ticker=ticker, form_type="8-K", limit=limit)

    @provider_operation
    def get_insider_form4_filings(self, ticker: str, limit: int = 15) -> list[SECFilingItem]:
        """Retrieve recent Form 4 insider ownership and transaction filings."""
        return self.get_recent_filings(ticker=ticker, form_type="4", limit=limit)

    @provider_operation
    def get_xbrl_facts_summary(self, ticker: str) -> SECXBRLCompanyFactsSummary:
        """Fetch summary of interactive XBRL financial disclosure concepts filed by an entity."""
        session = self.session
        cik, _ = resolve_cik(ticker, session=session)
        facts = fetch_sec_company_facts(cik, session=session)

        us_gaap = decode_sec_gaap_facts(facts)
        entity_name = facts.get("entityName", ticker)
        concept_names = list(us_gaap.keys())

        # Check which key metrics exist
        key_metrics_found = []
        for alias, concepts in GAAP_CONCEPT_ALIASES.items():
            if any(c in us_gaap for c in concepts):
                key_metrics_found.append(alias)

        return SECXBRLCompanyFactsSummary(
            ticker=ticker.upper(),
            cik=cik,
            entity_name=entity_name,
            available_gaap_concepts_count=len(concept_names),
            available_concepts_sample=concept_names[:10],
            key_metrics_available=key_metrics_found,
        )

    @provider_operation
    def get_xbrl_concept_timeseries(
        self,
        ticker: str,
        concept: str = "REVENUES",
        limit: int = 20,
    ) -> SECXBRLConceptTimeseries:
        """Fetch structured historical timeseries for a specific US-GAAP XBRL accounting concept."""
        session = self.session
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        cik, _ = resolve_cik(ticker, session=session)

        concept = concept.strip()
        facts = fetch_sec_company_facts(cik, session=session)
        us_gaap = decode_sec_gaap_facts(facts)

        # Match documented aliases by spelling so taxonomy tags retain their identity.
        candidates = GAAP_CONCEPT_ALIASES.get(concept, [concept])

        available = {tag: decode_sec_concept(us_gaap[tag]) for tag in candidates if tag in us_gaap}
        if available:
            # A taxonomy can retain obsolete tags indefinitely. Prefer the newest
            # reported period, with the declared alias order breaking ties.
            selected_concept = max(
                available, key=lambda tag: max((fact.end for fact in _concept_series(available[tag])[1]), default="")
            )
            decoded = available[selected_concept]
        else:
            # The direct endpoint distinguishes missing concepts from outages;
            # preserve that distinction rather than returning plausible emptiness.
            selected_concept = concept
            decoded = decode_sec_concept(fetch_sec_concept(cik, concept=concept, session=session))

        unit_key, observations = _concept_series(decoded)
        trimmed_obs = sorted(
            observations, key=lambda x: (x.end, x.filed or "", x.start or "", x.accn or ""), reverse=True
        )[:limit]

        latest_val = trimmed_obs[0].val if trimmed_obs else None
        latest_period = trimmed_obs[0].end if trimmed_obs else None

        return SECXBRLConceptTimeseries(
            ticker=ticker.upper(),
            cik=cik,
            concept=selected_concept,
            label=decoded.label or selected_concept,
            description=decoded.description,
            unit=unit_key,
            latest_value=latest_val,
            latest_period=latest_period,
            observations=trimmed_obs,
        )

    @provider_operation
    def search_cik(self, query: str, limit: int = 10) -> list[SECCIKLookupResult]:
        """Search SEC registrant CIK directory by ticker or company name."""
        session = self.session
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        matches = search_sec_entities(query=query, limit=limit, session=session)
        return [
            decode_model(
                SECCIKLookupResult,
                {"ticker": m["ticker"], "cik": m["cik"], "title": m["title"]},
                "sec SECCIKLookupResult",
            )
            for m in matches
        ]
