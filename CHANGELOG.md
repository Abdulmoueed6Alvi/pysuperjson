# Changelog

## 0.1.0 (2026-12-20)

First release.

- `serialize`, `deserialize`, `stringify`, `parse` and a `SuperJSON` class with
  the `dedupe` option, matching superjson 2.2.7.
- Dates, `undefined`, NaN / Infinity / -0, bigints, Maps, Sets, regular
  expressions, URLs, Errors (with `cause`), typed arrays, and shared or circular
  references, in both directions.
- `register_class`, `register_custom`, `register_symbol`, `allow_error_props`.
- `stringify` writes the same bytes superjson writes (key order, number
  format, escapes). Checked against superjson on thousands of random values,
  both ways.
