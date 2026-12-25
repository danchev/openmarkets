# Installation and runtime selection

Yahoo and all other built-in providers are included in the default `openmarkets`
installation. Use runtime options to select the tools you publish. To add
third-party providers, see [provider plugins](plugins.md).

```bash
# Default full catalog: 125 tools.
uvx --from 'openmarkets@latest' openmarkets

# Opt into the 12-tool curated overview.
uvx --from 'openmarkets@latest' openmarkets --profile overview

# Publish SEC filings only.
uvx --from 'openmarkets@latest' openmarkets --profile sec

# Publish every WSJ tool, including tools in mixed modules.
uvx --from 'openmarkets@latest' openmarkets --profile full --providers wsj

# Select multiple modules.
uvx --from 'openmarkets@latest' openmarkets --modules sec,macroeconomics
```

For a persistent virtual environment:

```bash
python -m pip install openmarkets
openmarkets
```

For a source checkout, use `uv sync --frozen --no-dev`, then
`uv run --frozen --no-dev openmarkets`. Contributors can use `uv sync --frozen`
for the development dependencies too.

## Providers

| Runtime provider ID | Published scope with `--profile full --providers` |
| --- | --- |
| `yahoo` | 92 Yahoo-capable tools, including portfolio calculations |
| `wsj` | 25 WSJ-capable market data and technical tools |
| `sec` | 9 SEC EDGAR tools |
| `fred` | 9 macroeconomic tools |
| `greenmarkets` | 1 fertilizer index tool |

The `openmarkets` distribution includes curl-cffi, yfinance, pandas, NumPy, and
parser security requirements alongside MCP and server dependencies. Use
`--providers` to control the published tools explicitly. `--providers all`, the
default, publishes every installed provider whose dependencies can be located;
installed [third-party plugins](plugins.md) are included unless
`OPENMARKETS_DISABLE_PLUGINS=1` is set in the environment or `.env`.

## Modules and profiles

Module names in runtime configuration accept underscores or hyphens.
Each module is also available as a profile.

| Module/profile | Providers |
| --- | --- |
| `analysis` | Yahoo |
| `commodities` | WSJ, Green Markets |
| `crypto` | Yahoo |
| `financials` | Yahoo |
| `fixed_income` | WSJ |
| `forex` | WSJ |
| `funds` | Yahoo |
| `holdings` | Yahoo |
| `macroeconomics` | FRED |
| `markets` | Yahoo, WSJ |
| `options` | Yahoo |
| `portfolio` | Yahoo |
| `screener` | Yahoo |
| `sec` | SEC |
| `sector_industry` | Yahoo |
| `stock` | Yahoo; shared history also supports WSJ |
| `technical_analysis` | Yahoo or WSJ prices; indicators computed locally |

Workflow profiles select individual tools, except `macro` and `portfolio`, which
include their complete specialist modules:

| Profile | Tools | Workflow |
| --- | ---: | --- |
| `overview` | 12 | Asset summaries, news, fundamentals, screening, markets and rates |
| `research` | 12 | Company fundamentals, estimates, ownership, filings and sector peers |
| `trading` | 12 | Historical/intraday prices, technical indicators and options analytics |
| `portfolio` | 9 | Portfolio risk, allocation, correlation, factors and backtesting |
| `macro` | 28 | Macroeconomics, fixed income, forex, commodities and markets |
| `full` (default) | 125 | Every module and tool |

The previous profile names remain accepted: `minimal` aliases `overview`,
`equities` aliases `research`, and `quant` aliases `portfolio`. These now expose
smaller workflows. To retain the previous broad access, choose `full` or select
complete modules explicitly.

```bash
uvx --from 'openmarkets@latest' openmarkets --profile research
uvx --from 'openmarkets@latest' openmarkets --profile trading
```

## Selection rules

`--profile` chooses a workflow or a complete specialist module. `--modules`
replaces the entire profile selection, including its tool allowlist, with complete
modules from a comma-separated list. `--providers` then restricts tools
within the selected modules; its default is `all`. The corresponding environment
variables are `OPENMARKETS_PROFILE`, `OPENMARKETS_MODULES`, and
`OPENMARKETS_PROVIDERS`.

These settings apply to both stdio and HTTP servers. For example,
`openmarkets --transport http --profile research` selects the research catalog
for an HTTP server. Hosted endpoints expose the operator's configured catalog;
clients cannot change its profile through a tool call. Use MCP `tools/list` to inspect the catalog a hosted endpoint actually exposes.

For example, this command publishes nine WSJ tools from two modules without
loading Yahoo:

```bash
uvx --from 'openmarkets@latest' openmarkets \
  --modules stock,technical-analysis --providers wsj
```

Shared history, indicator and index tools remain published when either Yahoo or
WSJ is enabled. Their `source` argument chooses an enabled implementation; omitting
it prefers Yahoo for history/indicators and WSJ for index snapshots. Single-source
tools disappear when their provider is disabled. Source capabilities overlap, so
the provider tool counts above are not additive. Source selection never performs
automatic fallback after a failure. Providers named in `--providers` with missing
dependencies cause a startup error with an installation command, whether or not
the selected tools use them; `all` skips them and logs a warning naming what is
missing. Unknown selections are rejected.
Dependency preflight checks whether Python can locate the required modules; it
does not execute all imports or test binary compatibility, credentials, network
access, or upstream service health. Schema export and the health endpoint are
therefore not provider readiness checks.

## Packaging and migration

A plain `pip install openmarkets` includes every built-in provider's dependencies.
The distribution no longer publishes extras. Replace old extra-based package
requirements with `openmarkets`, retaining version constraints and runtime flags.
The plugin, Cursor install link, container, and MCP Registry launcher use this
plain installation. The console script names are unchanged.

`openmarkets` remains one distribution: upgrading in place keeps the server and
its commands. Built-in providers are plugins inside it, and third-party
providers install as separate distributions; see [provider plugins](plugins.md).

### Python API changes

Published tool names, arguments, modules, and profiles are unchanged. Python
callers are affected as follows.

| Change | What to do |
| --- | --- |
| Provider code moved under `openmarkets.providers.<name>` | The former modules (`openmarkets.repositories.stock`, `openmarkets.services.sec`, `openmarkets.core.wsj`, and the others) still import, as the same module objects, with a `DeprecationWarning` naming the new path. Service classes remain importable from `openmarkets.services` |
| `get_history` and the `history_repository` property moved from `StockService` to `PriceHistoryService` | Use them on `PriceHistoryService`. `StockService` no longer accepts `history_repository=`; pass the repository to `PriceHistoryService(repository)` |
| `get_global_indices` and `get_volatility_vix` moved from `MarketsService` to `MarketIndexService`; `MarketsService.wsj_repository` is gone | Call them on `MarketIndexService`; inject a WSJ source as shown below |
| `openmarkets.repositories.markets.BENCHMARKS` moved | The old import still returns the same `(alias, Yahoo symbol, name, region)` rows, with a `DeprecationWarning`. Use `openmarkets.providers.yahoo.repositories.markets.YAHOO_BENCHMARKS`, or `openmarkets.plugin.BENCHMARKS` for `(alias, name, region)` without Yahoo symbols |
| `get_fertilizer_price_index` moved from `CommoditiesService` to `FertilizerService`; `CommoditiesService.fertilizer_repository` is gone | Call it on `FertilizerService`, and use its `repository` property |
| These four constructors take one optional dependency, then keyword-only `session` and `runtime` | `MarketsService(repository, wsj_repository)` now raises `TypeError` instead of silently treating the second argument as something else. Inject index sources with `MarketIndexService(sources={"wsj": repository})` |
| `source` and `adjustment` result fields are open strings, not fixed enumerations | Plugins can add sources. `adjustment` must still begin with the source name |
| The static catalogs in `openmarkets.core.profiles` (`MODULES`, `TOOL_CAPABILITIES`, `PROVIDER_NAMES`, `PROFILES`, `PROFILE_NAMES`, `PROFILE_SERVICE_NAMES`), their types (`ModuleSpec`, `ToolCapability`, `ModuleSelection`), and `select_surface` are gone, including where other `core` modules and `openmarkets.services` re-exported them | Read `openmarkets.core.registry.get_registry()`, `profile_catalog()`, and `openmarkets.core.catalog.resolve_catalog()` instead |
| `load_service`, `tool_sources`, and `module_sources` in `openmarkets.core.profiles` are gone | Import service classes from `openmarkets.services`. For the sources of a tool, use `get_registry().tool_sources(module, tool)`, or `resolve_catalog().tools[tool].sources` for the enabled ones |
| `service_cached` stores only results that satisfy the declared return type, and `cached`, `service_cached`, and `provider_operation` refuse coroutines and generators | Return the declared model rather than a dict standing in for it |
| `ProviderRuntime()` without `providers` enables the installed providers, not every registered one | Name providers to require them: `ProviderRuntime(providers=frozenset({"yahoo"}))` fails with the install command when a dependency is missing |

Routed results are now checked before they are returned or cached. A history
must be for the requested symbol, period, interval, and session, come from the
selected source, declare the adjustment that was requested, contain at least
one close, and have timezone-aware, strictly increasing timestamps. A plugin's
history must also be sampled at the requested interval. An index snapshot must describe only distinct, known
benchmarks from the selected source, with positive levels and ISO dates, and
account for the rest in `missing_symbols`. Violations raise
`ProviderContractError`, and an empty result raises `DataUnavailableError`.
The exact rules are listed under
[provider plugins](plugins.md#4-contribute-sources-to-routed-tools).

Each server resolves its tool surface once: which providers are enabled, which
tools are published, and which sources serve them. Registration, request
routing, and the `openmarkets://reference/providers` resource all read that one
catalog. A direct Python caller without a server gets the default catalog of
the installation, so both choose the same source when `source` is omitted.

Python-version markers retain the existing NumPy minimums for Python 3.11/3.12,
3.13, and 3.14. Development dependency groups remain separate from distribution
requirements.

Python callers can import provider schemas and numerical helpers directly after
a normal installation. Runtime filtering avoids loading unselected providers,
but does not remove their installed dependencies.


## Context usage

The opt-in overview profile avoids detailed statement schemas, raw option chains, and
large aggregate reports. Workflow definitions are checked against catalog-size
budgets. Actual model context depends on how the MCP client handles descriptions,
input schemas, output schemas, and tool discovery; catalog size is not a token
billing guarantee. Tool results, especially histories and news, consume context
separately. Use short historical periods and bounded result counts where available.

Profiles are selected at startup. Change the launch arguments or environment and
restart/reconnect to change the exposed tools. Provider filtering only narrows the
selected profile: use `--profile full --providers wsj` for WSJ-backed tools, or
`--profile sec` for SEC tools (the overview profile contains no SEC tools).
