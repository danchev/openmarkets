# openmarkets-plugin-example

A minimal third-party provider plugin for OpenMarkets. It serves deterministic
synthetic data so it can be exercised offline; it is a template, not a data
source.

```bash
# Needs an OpenMarkets release newer than 0.1.0b7, the first with the plugin API.
pip install openmarkets ./examples/openmarkets-plugin-example
openmarkets --providers example --export-schema -
```

It contributes:

- a new `example` module with one tool, `get_example_quote`;
- an `example` source for the built-in `get_history` and technical-analysis
  tools, selectable with `source="example"`.

See [docs/plugins.md](../../docs/plugins.md) for the plugin contract.
