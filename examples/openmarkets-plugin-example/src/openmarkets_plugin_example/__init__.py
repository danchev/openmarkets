"""Manifest for the example provider.

Keep this module import-light: it is loaded whenever the server validates its
configuration. Services and sources are named by string and imported only when
the provider is selected.
"""

from openmarkets.plugin import PRICE_HISTORY_PORT, ProviderPlugin, ServiceContribution, SourceContribution

plugin = ProviderPlugin(
    name="example",
    description="Example: deterministic synthetic quotes and price histories for plugin development.",
    # Importable module names checked before this provider loads.
    requires=(),
    install_hint="openmarkets-plugin-example",
    services=(
        # A new module with its own tools. Declaring the tool names lets
        # OpenMarkets detect collisions before importing the service.
        ServiceContribution(
            "example",
            "openmarkets_plugin_example.service:ExampleService",
            tools=("get_example_quote",),
        ),
    ),
    sources=(
        # An additional source for the built-in get_history and technical
        # analysis tools. Built-in sources have priorities 50 and 100.
        SourceContribution(PRICE_HISTORY_PORT, "openmarkets_plugin_example.source:ExampleHistorySource", priority=10),
    ),
)
