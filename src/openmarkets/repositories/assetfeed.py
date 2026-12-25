"""Repository adapter for AssetFeed daily series.

API reference:
https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=openmarkets
"""

from typing import Any, Protocol

from openmarkets.core.assetfeed import API_KEY_ENV, assetfeed_api_key
from openmarkets.core.exceptions import APIError, DataUnavailableError, ProviderContractError, ProviderUnavailableError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation
from openmarkets.schemas.assetfeed import AssetClass, AssetFeedDays, AssetFeedSeries, SeriesKind

_CHART_URL = "https://api.assetfeed.com/api/v2/get_chart_data"


class AssetFeedRepository(Protocol):
    """Protocol defining AssetFeed repository operations."""

    def get_series(
        self, identifier: str, asset_class: AssetClass, kind: SeriesKind, days: AssetFeedDays
    ) -> AssetFeedSeries:
        """Fetch one daily series for an asset."""
        ...


def _error_field(response: Any, field: str) -> str:
    """Read an optional detail from an error body without requiring one."""
    try:
        value = response.json()["error"][field]
    except (ValueError, KeyError, TypeError):
        return ""
    return value if isinstance(value, str) else ""


def _check_status(response: Any) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 401:
        raise APIError(f"AssetFeed rejected the API key (HTTP 401). Check {API_KEY_ENV}.")
    if status == 403 and _error_field(response, "code") == "tier_restricted":
        raise APIError("AssetFeed: this key does not include that many days, use 7 or fewer (HTTP 403).")
    if status == 403:
        raise APIError(f"AssetFeed refused this request (HTTP 403). Check {API_KEY_ENV}.")
    if status in (404, 422):
        reason = _error_field(response, "message")
        raise DataUnavailableError(f"AssetFeed has no data for this request (HTTP {status}). {reason}".strip())
    if status == 429 and _error_field(response, "code") == "rate_limited":
        raise ProviderUnavailableError("AssetFeed: too many requests for now, try again later (HTTP 429).")
    if status == 429:
        resets_at = _error_field(response, "resets_at")
        retry = f" It resets at {resets_at}." if resets_at else ""
        raise ProviderUnavailableError(f"AssetFeed: this key has no requests left for now (HTTP 429).{retry}")
    if status >= 500:
        raise ProviderUnavailableError(f"AssetFeed is unavailable (HTTP {status})")
    raise APIError(f"AssetFeed request failed (HTTP {status})")


class AssetFeedAPIRepository(ProviderAdapter):
    """AssetFeed REST implementation. The key is read from the environment on each request."""

    @provider_operation
    def get_series(
        self, identifier: str, asset_class: AssetClass, kind: SeriesKind, days: AssetFeedDays
    ) -> AssetFeedSeries:
        identifier = identifier.strip()
        if not identifier:
            raise ValueError("identifier must not be empty")
        key = assetfeed_api_key()
        if not key:
            raise APIError(f"Set {API_KEY_ENV} to use AssetFeed")
        response = self.session.get(
            _CHART_URL,
            params={"class": asset_class, "identifier": identifier, "kind": kind, "days": days},
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            allow_redirects=False,
        )
        _check_status(response)
        return _decode(response, asset_class, identifier, kind)


def _decode(response: Any, asset_class: AssetClass, identifier: str, kind: SeriesKind) -> AssetFeedSeries:
    try:
        data = response.json()["data"]
        if data["kind"] != kind:
            raise ProviderContractError(f"AssetFeed: malformed reply, expected a '{kind}' series")
        name, unit, rows = data["asset"]["name"], data["unit"], data["series"]
        points = [{"date": row["date"], "value": row["value"]} for row in rows]
    except (ValueError, KeyError, TypeError) as exc:
        raise ProviderContractError("AssetFeed: malformed reply") from exc
    result = decode_model(
        AssetFeedSeries,
        {
            "asset_class": asset_class,
            "identifier": identifier,
            "name": name,
            "unit": unit,
            "series": points,
            "latest_date": None,
            "latest_value": None,
        },
        "AssetFeed",
    )
    result.series.sort(key=lambda point: point.date)
    if kind == "index" and any(point.value is not None and point.value > 100 for point in result.series):
        raise ProviderContractError("AssetFeed: malformed reply, sentiment must be between 0 and 100")
    latest = next((point for point in reversed(result.series) if point.value is not None), None)
    if latest is not None:
        result.latest_date, result.latest_value = latest.date, latest.value
    return result
