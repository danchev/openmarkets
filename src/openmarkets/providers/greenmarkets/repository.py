"""Green Markets fertilizer-index source, independent of WSJ transport."""

import math
from datetime import datetime, timezone
from typing import Any

from openmarkets.core.exceptions import DataUnavailableError, ProviderContractError
from openmarkets.core.provider import ProviderAdapter, decode_model, provider_operation
from openmarkets.schemas.commodities import FertilizerIndexSeries, FertilizerPoint

FERTILIZER_URL = "https://fertilizerpricing.com/wp-content/themes/greenmarkets/fcharts/fchart_lib/json/data_open.php"


def _decode_points(payload: Any) -> list[FertilizerPoint]:
    """Decode one benchmark series; null prices are gaps, malformed rows are errors.

    Normalize ordering here so callers need not know the provider's delivery
    order. Duplicate timestamps are ambiguous and must not silently overwrite
    observations. Do not infer dates or truncate fractional timestamps.
    """
    if isinstance(payload, list):
        if not payload:
            raise DataUnavailableError("No fertilizer index observations are available.")
        if len(payload) != 1:
            raise ProviderContractError("Green Markets returned multiple ambiguous benchmark series")
        payload = payload[0]
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ProviderContractError("Green Markets response must contain a list of observations")

    points: list[FertilizerPoint] = []
    timestamps: set[int] = set()
    for row in payload["data"]:
        if not isinstance(row, list) or len(row) < 2:
            raise ProviderContractError("Green Markets observation must contain a timestamp and price")
        raw_timestamp, price = row[:2]
        if isinstance(raw_timestamp, bool) or not isinstance(raw_timestamp, (int, float)):
            raise ProviderContractError("Green Markets timestamp must be numeric milliseconds")
        if isinstance(raw_timestamp, float) and (not math.isfinite(raw_timestamp) or not raw_timestamp.is_integer()):
            raise ProviderContractError("Green Markets timestamp must contain finite whole milliseconds")
        timestamp = int(raw_timestamp)
        try:
            observation_date = datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc).date().isoformat()
        except (OverflowError, OSError, ValueError) as exc:
            raise ProviderContractError("Green Markets timestamp is outside the supported date range") from exc
        if timestamp in timestamps:
            raise ProviderContractError("Green Markets returned duplicate observation timestamps")
        timestamps.add(timestamp)
        if price is None:
            continue
        point = decode_model(
            FertilizerPoint,
            {"timestamp": timestamp, "date": observation_date, "price_index": price},
            "Green Markets observation",
        )
        points.append(point.model_copy(update={"price_index": round(point.price_index, 2)}))
    if not points:
        raise DataUnavailableError("No fertilizer index price observations are available.")
    return sorted(points, key=lambda point: point.timestamp)


class GreenMarketsRepository(ProviderAdapter):
    @provider_operation
    def get_fertilizer_index(self) -> FertilizerIndexSeries:
        """Fetch dated benchmark observations using the owning session's timeout."""
        response = self.session.get(FERTILIZER_URL)
        response.raise_for_status()
        points = _decode_points(response.json())
        latest = points[-1]
        return FertilizerIndexSeries(
            name="Green Markets North American Fertilizer Price Index",
            provider="Green Markets / Bloomberg / Dow Jones",
            unit="USD/short ton index",
            latest_price=latest.price_index,
            latest_date=latest.date,
            data_points=points,
        )
