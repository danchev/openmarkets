"""Canonical sector names preserve existing imports and presentation ordering."""

from pydantic import TypeAdapter

from openmarkets.core.constants import SECTOR_INDUSTRY_MAPPING, SECTORS, SectorEnum
from openmarkets.schemas.sector_industry import SectorEnum as SchemaSectorEnum


def test_sector_values_format_as_yahoo_identifiers():
    # Yahoo interpolates sector keys into URLs; MCP passes validated enum members.
    for sector in SectorEnum:
        assert f"/sectors/{sector}" == f"/sectors/{sector.value}"


def test_sector_catalog_exports_and_public_orderings_remain_compatible():
    assert SchemaSectorEnum is SectorEnum
    assert SECTORS == [
        "technology",
        "healthcare",
        "financial-services",
        "consumer-cyclical",
        "communication-services",
        "industrials",
        "consumer-defensive",
        "energy",
        "utilities",
        "real-estate",
        "basic-materials",
    ]
    assert TypeAdapter(SchemaSectorEnum).json_schema()["enum"] == [
        "technology",
        "healthcare",
        "financial-services",
        "industrials",
        "energy",
        "utilities",
        "real-estate",
        "communication-services",
        "consumer-defensive",
        "consumer-cyclical",
        "basic-materials",
    ]
    assert set(SECTORS) == {sector.value for sector in SectorEnum} == set(SECTOR_INDUSTRY_MAPPING)
    assert list(SECTOR_INDUSTRY_MAPPING) == sorted(SECTORS)
    assert all(type(key) is str for key in SECTOR_INDUSTRY_MAPPING)
