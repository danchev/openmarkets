# Provider plugins

Every data provider is a plugin. The five built-in providers (`yahoo`, `wsj`,
`sec`, `fred`, `greenmarkets`) ship inside `openmarkets`; anyone can
publish another provider as a separate distribution. Both kinds register the
same way and are selected with the same `--providers`, `--modules`, and
`--profile` options.

## Installing providers

| Command | Result |
| --- | --- |
| `pip install openmarkets` | The server with every built-in provider |
| `pip install openmarkets-acme` | A third-party provider, in the same environment |

`openmarkets` is a single distribution with no extras. Installing the built-in
providers separately is not offered yet: it needs a packaging change that keeps
in-place upgrades safe.

`--providers all` (the default) means every installed provider whose
dependencies can be located. Naming a provider makes it a requirement:
`--providers acme` with a missing dependency is refused with the install
command, whether or not the selected tools use that provider. The same rule
applies to `Settings(providers=...)` and `ProviderRuntime(providers=...)`.

Installing a third-party plugin enables it. Its tools join the `full` profile,
its modules become profiles, and its sources join the built-in multi-source
tools as additional choices; installing a plugin never changes which source
answers a request that names none (see
[Contribute sources](#4-contribute-sources-to-routed-tools)). At startup the
server logs each third-party plugin it enables and the distribution it came
from. Set `OPENMARKETS_DISABLE_PLUGINS=1`, in the environment or in the `.env`
file the other settings are read from, to ignore third-party plugins; a value
that is neither on nor off stops startup. Or pass
`--providers` to publish an explicit set. A plugin runs with the server's
privileges: install only plugins you trust.

### What a plugin cannot do

- **Replace or shadow anything built in.** A plugin is rejected as a whole if
  its manifest fails to import or tries to exit, is malformed, reuses a
  provider name (including one that another installed plugin also claims, in
  which case neither is kept), declares a tool name that is already published, names a port
  that does not exist, or names a module after a profile (`full`, `overview`, `research`, and the others). The
  server logs the reason at `ERROR` and starts without it; the built-in tools
  are unaffected. Between two third-party plugins claiming one tool, the one
  whose name sorts first is kept.
- **Publish a tool under another name.** A tool is published under the name
  its manifest declares, which is the method's attribute name on the service
  class, whatever the underlying function is called. After registration the
  server compares what was published with what was resolved and refuses to
  start on any difference.
- **Publish tools when it is not selected.** Every service belongs to the
  provider that contributed it, including services routed over a built-in port.
  `--providers wsj` publishes WSJ's tools and nothing from any plugin.
- **Answer for another provider or another request.** Results of routed tools
  are checked before they are returned or cached; see
  [Contribute sources](#4-contribute-sources-to-routed-tools).

Naming a rejected provider in `--providers` stops startup with the reason it
was rejected.

A manifest can be valid while the code behind it is not:

- a service or source that fails to import or to construct, that does not
  derive from `ServiceAdapter` or `ProviderAdapter`, or that does not keep the
  runtime it was constructed with;
- a service whose `@tool` methods differ from its declaration, or that
  registers anything else;
- a tool the MCP SDK cannot publish, for example one with a parameter type
  that has no JSON schema;
- a routed tool whose `source` argument is missing, has a default other than
  `None`, has an alias, or carries its own constraints or validators
  (descriptions are fine);
- a coroutine or generator decorated with `service_cached` or
  `provider_operation`, which accept plain functions only;
- a source whose port operations are missing, do not accept the port's calls,
  or are coroutines or generators.

All of this is checked while the server starts. With the default
`--providers all`, such a plugin is logged at `ERROR` and left out entirely,
and the server starts with everything else. Naming it in `--providers` makes
it a requirement, so startup then fails with the reason.
A dependency in `requires` that cannot be located means `all` skips the
provider; the server logs a warning naming it, its missing modules, and its
install hint.

## Writing a provider

A complete, offline example lives in
[`examples/openmarkets-plugin-example`](https://github.com/danchev/openmarkets/tree/master/examples/openmarkets-plugin-example).

### 1. Declare the entry point

```toml
[project]
name = "openmarkets-acme"
dependencies = ["openmarkets>0.1.0b7"]  # the first release with the plugin API

[project.entry-points."openmarkets.providers"]
acme = "openmarkets_acme:plugin"
```

### 2. Write the manifest

The manifest is imported whenever the server validates its configuration, so keep its
module import-light. Services and sources are named by `"package.module:Class"`
strings and imported only when the provider is selected.

```python
# openmarkets_acme/__init__.py
from openmarkets.plugin import PRICE_HISTORY_PORT, ProviderPlugin, ServiceContribution, SourceContribution

plugin = ProviderPlugin(
    name="acme",  # the --providers name
    description="Acme: delayed quotes and daily histories.",
    requires=("acme_sdk",),  # importable modules checked before loading
    install_hint="openmarkets-acme",  # shown when one is missing
    services=(ServiceContribution("acme", "openmarkets_acme.service:AcmeService", tools=("get_acme_quote",)),),
    sources=(SourceContribution(PRICE_HISTORY_PORT, "openmarkets_acme.history:AcmeHistory", priority=10),),
)
```

| Field | Meaning |
| --- | --- |
| `name` | Lowercase identifier, unique across installed providers; `all` is reserved |
| `description` | Shown in the `openmarkets://reference/providers` resource |
| `requires` | Dotted import names that must be discoverable. They are located on disk without importing them or their parent packages, so a submodule that a package only makes available when imported (by changing `__path__`, for example) is reported missing; list the parent package instead. `all` skips a provider with a missing one; naming the provider produces an actionable startup error |
| `install_hint` | Requirement shown in that error |
| `services` | Service classes this provider publishes into modules |
| `sources` | Implementations of ports served by routed tools |
| `api_version` | Plugin API version; defaults to the current one. A plugin with another version is rejected |

### 3. Contribute services

A `ServiceContribution` publishes one service class into a module. Use a new
module name for a new tool group, or an existing one to extend it (the built-in
Green Markets provider adds its fertilizer tool to `commodities`).

```python
# openmarkets_acme/service.py
from openmarkets.plugin import ProviderRuntime, ServiceAdapter, service_cached, tool


class AcmeService(ServiceAdapter):
    def __init__(self, *, runtime: ProviderRuntime | None = None):
        super().__init__(runtime=runtime)

    @tool
    @service_cached(ttl=60.0)
    def get_acme_quote(self, symbol: str) -> AcmeQuote:
        """Retrieve the latest delayed Acme quote for a symbol."""
        ...
```

- A service must derive from `ServiceAdapter`. The server constructs services
  as `Service(runtime=runtime)`. Pass the
  runtime to `ServiceAdapter` and to every repository or service you construct
  yourself; `self.runtime` returns it. The runtime carries this server's
  enabled providers, session, cache, and capacity. A component without one
  behaves as a direct Python caller and chooses among every installed
  provider, so a service that does not keep its runtime is refused.
- Only methods marked `@tool` are published. The first docstring paragraphs
  become the tool description; type annotations become its schemas.
- `self.session` is the server's shared `curl_cffi` session; `self.gather`
  runs sub-requests within the server's capacity and deadline.
- `tools` is required and names every `@tool` method of the service. Tool
  names are global, so ownership conflicts are found from the manifests alone,
  before any service is imported; a plugin declaring a name that is already
  published is rejected. A service whose `@tool` methods differ from its
  declaration stops registration.
- A module name may not be a profile name, because every module is also a
  profile.
- A contribution may set `port` to publish its own tools over a routed port
  (see below). They are published only when your provider is selected, and
  then need your provider's dependencies as well as the source's. Such a
  service's tools must each take a `source` argument that defaults to `None`,
  so that an omitted source follows the server's preference order, and it
  chooses a source with
  `self.resolve_source("tool_name", source)`, which considers only the sources
  this server enables.
- The entry-point name must equal the manifest's `name`.

### 4. Contribute sources to routed tools

Some tools are published once by the core package and routed to whichever
enabled provider implements their port. A `SourceContribution` adds your
provider to that choice; the tool's `source` argument and schema then accept
your provider name.

| Port | Routed tools | Protocol |
| --- | --- | --- |
| `price_history` | `get_history` and the eight technical-analysis tools | `openmarkets.plugin.PriceHistorySource` |
| `market_indices` | `get_global_indices`, `get_volatility_vix` | `openmarkets.plugin.MarketIndexSource` |

```python
# openmarkets_acme/history.py
from openmarkets.plugin import ProviderAdapter, provider_operation
from openmarkets.schemas.history import PriceBar, PriceHistory


class AcmeHistory(ProviderAdapter):
    @provider_operation
    def get_history(self, ticker, period="1y", interval="1d", *, extended_hours=False, adjusted=False):
        ...
        return PriceHistory(symbol=ticker, source="acme", adjustment="acme_native", ...)
```

- A source must derive from `ProviderAdapter`, which provides the
  `Source(session=..., runtime=...)` constructor the server uses and
  `self.session`. If you override the constructor, pass both on.
- Report your provider name as `source` and an `adjustment` policy that starts
  with it. A result attributed to another provider is rejected.
- Answer the request that was made; anything else raises
  `ProviderContractError` and is not cached.
    - Every result is validated against its schema again when it is returned.
      Values set by assignment, `model_copy(update=...)`, or `model_construct`
      are not validated by pydantic, so a boolean, a string, or NaN in place of
      a price is refused here before any indicator is computed from it.
      The rules are those of the core model even if you return a subclass, and
      callers receive the core model, so NumPy scalars become floats.
    - A history carries the requested symbol (upper-cased), `period`,
      `interval`, and `extended_hours`, and contains at least one close.
    - Its `adjustment` policy is `<source>_split_dividend_adjusted`
      (`openmarkets.plugin.SPLIT_DIVIDEND_ADJUSTED`) for an `adjusted=True`
      request and for no other request. The values cannot show which
      adjustment was applied, so this declaration is what is checked. If you
      cannot adjust, raise `ValueError`.
    - Its timestamps are timezone-aware and strictly increasing as instants,
      so local times that repeat an hour when daylight saving ends are fine.
    - Its bars are sampled at the requested interval. Skipped bars and irregular
      gaps are fine. A series is refused if its bars are typically less than
      70% of the interval apart, or if it is regular at a coarser interval that
      the tool supports, such as weekly bars for a `1d` request. This is a
      safeguard, not proof: spacings that are no supported interval (`2h`, for
      example), sessions split by a lunch break, and short series around
      holidays can pass. If an instrument really trades that regularly,
      include the skipped bars without a `close`. The last bar may still be
      forming and is not judged, series of five bars or fewer are not judged,
      and neither are `5d` bars.
    - An index quote uses the alias, name, and region of
      `openmarkets.plugin.BENCHMARKS`, a positive finite numeric level
      (booleans and numeric strings are refused), and a `date`
      that begins with an ISO calendar date no more than a day after the
      snapshot's `as_of`.
    - An index snapshot quotes each benchmark at most once, lists exactly the
      others in `missing_symbols`, and reports `component_errors` only for
      benchmarks that are missing.
- A source must implement every operation of its port with a signature that
  accepts every call the protocol allows: the required arguments alone, every
  argument as declared, and every argument by name. Additional optional
  parameters are fine. Operations are plain functions that return their
  result, not coroutines or generators. This is checked when the server starts
  and each time a source is opened. What an operation does when called cannot
  be checked in advance; a failure there is reported for that request only.
- Raise `ValueError` for options you do not support. The server never falls
  back to another source after a failure.
- When a request omits `source`, the most preferred enabled source is used.
  Built-in priorities are 100 and 50: Yahoo then WSJ for `price_history`, WSJ
  then Yahoo for `market_indices`. Ties are broken by name.
    - With the default `--providers all`, third-party sources always follow
      the built-in ones, whatever `priority` they declare. Installing a
      package cannot change where an unqualified request gets its data.
    - When the operator names providers, for example
      `--providers acme,yahoo,wsj`, declared priorities apply to all of them,
      so `priority=500` makes `acme` the default on that server.
    - A request can always name your provider in `source`.

### 5. Report failures consistently

Decorate I/O methods with `provider_operation` to translate transport failures,
and raise the shared exception types for everything else.

| Exception | Use for |
| --- | --- |
| `DataUnavailableError` | The provider has no data for a valid request |
| `ProviderContractError` | The upstream response has an unexpected shape |
| `ProviderUnavailableError` | Timeouts, rate limits, and other temporary upstream failures |
| `ValueError` | Invalid or unsupported arguments |

`decode_model`, `provider_model`, `require_mapping`, and `require_dataframe`
validate upstream payloads at the boundary and raise these types for you.

## Stability

`openmarkets.plugin` is the supported import surface for plugins, together with
the result models under `openmarkets.schemas`. Other modules may change between
releases. `API_VERSION` changes when a manifest or port contract changes
incompatibly.
