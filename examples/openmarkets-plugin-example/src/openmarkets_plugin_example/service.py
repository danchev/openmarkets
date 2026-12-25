"""A service publishing one MCP tool in a new ``example`` module."""

from pydantic import BaseModel

from openmarkets.plugin import ProviderRuntime, ServiceAdapter, service_cached, tool
from openmarkets_plugin_example.source import synthetic_closes


class ExampleQuote(BaseModel):
    symbol: str
    price: float
    source: str = "example"


class ExampleService(ServiceAdapter):
    """OpenMarkets constructs services as ``Service(runtime=runtime)``."""

    def __init__(self, *, runtime: ProviderRuntime | None = None):
        super().__init__(runtime=runtime)

    @tool
    @service_cached(ttl=60.0)
    def get_example_quote(self, symbol: str) -> ExampleQuote:
        """Retrieve a deterministic synthetic quote for plugin development.

        The value has no market meaning and must not be used for research.
        """
        cleaned = symbol.strip().upper()
        if not cleaned:
            raise ValueError("symbol must not be blank")
        return ExampleQuote(symbol=cleaned, price=synthetic_closes(cleaned, 1)[0])
