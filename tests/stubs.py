"""Results of the declared types; the service cache stores no other."""

from openmarkets.schemas.stock import StockFastInfo


def fast_info(price: float) -> StockFastInfo:
    values = {
        field.alias or name: "x" if field.annotation is str else price
        for name, field in StockFastInfo.model_fields.items()
        if field.is_required()
    }
    return StockFastInfo.model_validate(values)
