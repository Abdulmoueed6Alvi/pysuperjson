# pysuperjson

Read and write [superjson](https://github.com/flightcontrol-hq/superjson)
payloads in Python.

superjson is the JavaScript library (about 22 million npm downloads a week)
that tRPC, Next.js and Blitz apps use to send values plain JSON loses: dates,
`Map`, `Set`, `bigint`, `undefined`, `NaN`, regular expressions, errors and
shared or circular references. When a Python service has to talk to one of
those apps, the payloads look like this:

```json
{"json":{"at":"2026-12-20T06:30:15.123Z","ids":["1","2"]},
 "meta":{"values":{"at":["Date"],"ids":["set",{"0":["bigint"],"1":["bigint"]}]},"v":1}}
```

`pysuperjson` turns that into real Python values and back, and writes **the
same bytes superjson writes**, so both sides can read each other's output.

```sh
pip install pysuperjson
```

No dependencies. Python 3.10+. Fully typed.

## Quick start

```python
from datetime import datetime, timezone
import pysuperjson

text = pysuperjson.stringify({
    "at": datetime(2026, 12, 20, 6, 30, tzinfo=timezone.utc),
    "tags": pysuperjson.JSSet(["python", "trpc"]),
    "big": 2**70,
})
# {"json":{"at":"2026-12-20T06:30:00.000Z","tags":["python","trpc"],"big":"1180591620717411303424"},
#  "meta":{"values":{"at":["Date"],"tags":["set"],"big":["bigint"]},"v":1}}

value = pysuperjson.parse(text)
value["at"]        # datetime(2026, 12, 20, 6, 30, tzinfo=timezone.utc)
value["big"] + 1   # 1180591620717411303425
```

`serialize` / `deserialize` work with the `{"json": ..., "meta": ...}` dict
instead of a string, which is what you need when the payload sits inside a
bigger JSON body (a tRPC response, say).

## Types

| JavaScript            | Python, writing                                  | Python, reading       |
|-----------------------|--------------------------------------------------|-----------------------|
| `Date`                | `datetime` (naive = UTC), `date`                 | `datetime` in UTC     |
| `bigint`              | `BigInt`, or any `int` beyond ±(2⁵³−1)           | `BigInt` (an `int`)   |
| `undefined`           | `pysuperjson.undefined`                          | `undefined`           |
| `NaN`, `±Infinity`, `-0` | `float`                                       | `float`               |
| `Map`                 | `JSMap`, or a `dict` with non-string keys        | `JSMap`               |
| `Set`                 | `JSSet`, `set`, `frozenset`                      | `JSSet`               |
| `RegExp`              | `JSRegExp`, compiled `re.Pattern`                | `JSRegExp`            |
| `URL`                 | `URL` (a `str`)                                  | `URL`                 |
| `Error`               | any exception (`__cause__` becomes `cause`)      | `JSError`             |
| typed arrays          | `TypedArray`, `array.array`; `bytes` = `Uint8Array` | `TypedArray`; `bytes` |
| plain object / array  | `dict` with string keys, `list`, `tuple`, dataclass | `dict`, `list`     |

`JSMap` and `JSSet` keep insertion order and follow JavaScript's rules: keys
can be dicts or lists, and only strings, numbers, booleans, `None` and bigints
match by value; everything else matches by identity, exactly as in a JS
`Map`. Python `set`s have no order, so use `JSSet` when the order matters.

Numbers JavaScript cannot hold exactly come back as floats, as `JSON.parse`
would give them. Plain `dict` keys are written in JavaScript's order (integer
keys first), which is what keeps the output byte-identical.

## Shared and circular references

The same object in two places stays the same object after a round trip, and
cycles work:

```python
shared = {"id": 1}
node = {"a": shared, "b": shared}
node["self"] = node

back = pysuperjson.parse(pysuperjson.stringify(node))
back["a"] is back["b"]    # True
back["self"] is back      # True
```

`SuperJSON(dedupe=True)` writes a repeated object once and `null` elsewhere,
like superjson's `dedupe` option.

## Classes, custom types and symbols

```python
from dataclasses import dataclass
from decimal import Decimal
from pysuperjson import SuperJSON

@dataclass
class Point:
    x: int
    y: int

sj = SuperJSON()
sj.register_class(Point)                      # sent as ["class", "Point"]
sj.register_custom("decimal.js",              # sent as ["custom", "decimal.js"]
                   lambda v: isinstance(v, Decimal), str, Decimal)
sj.allow_error_props("code")                  # send exc.code with exceptions

sj.parse(sj.stringify([Point(1, 2), Decimal("9.99")]))   # [Point(x=1, y=2), Decimal('9.99')]
```

Use the same identifiers the JavaScript side registered. `register_class`
takes `allow_props=[...]` to send only some attributes, and
`register_symbol(sentinel, "id")` maps a Python sentinel object to a
registered JavaScript symbol.

## Talking to tRPC

With `transformer: superjson`, a tRPC query input goes in the URL as a
superjson payload and the answer's `result.data` is one too:

```python
import json, urllib.parse, urllib.request
import pysuperjson

query = pysuperjson.json_dumps(pysuperjson.serialize({"limit": 10}))
url = "https://example.com/api/trpc/post.list?input=" + urllib.parse.quote(query)
body = json.load(urllib.request.urlopen(url))
posts = pysuperjson.deserialize(body["result"]["data"])
```

`examples/trpc_client.py` shows the whole exchange without a network call.

## Compatibility

- Format: superjson 2.2 (`"v": 1` paths), and older payloads without `v`.
- Tested against superjson 2.2.7 on Node 22: thousands of random values with
  maps, sets, errors, typed arrays, odd keys and shared references are written
  by JavaScript and re-written by Python byte for byte, and the other way
  round.
- Like superjson, keys `__proto__`, `constructor` and `prototype` are refused.
- Dates have millisecond precision. Years outside 1–9999 cannot be a Python
  `datetime`; such dates (and unreadable ones) are read as `None`.
- Unregistered dataclasses are written as plain objects.

## Development

```sh
pip install -e ".[dev]"
(cd tests/js && npm install)       # superjson, for the cross-language tests
pytest
ruff check . && ruff format --check . && mypy
```

Without Node the cross-language tests are skipped; `PYSUPERJSON_REQUIRE_JS=1`
makes them required (CI sets it).

## License

MIT. pysuperjson is a port of superjson by Simon Knott and contributors (MIT).
It is not affiliated with the superjson project.
