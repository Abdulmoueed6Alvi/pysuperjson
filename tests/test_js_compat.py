"""Cross-language checks against superjson itself (JavaScript, run with Node).

The tests need Node and ``npm install`` in tests/js. Without them they are
skipped, unless PYSUPERJSON_REQUIRE_JS=1 is set (as in CI).
"""

from __future__ import annotations

import json
import math
import os
import random
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from pysuperjson import URL, BigInt, JSError, JSMap, JSRegExp, JSSet, SuperJSON, TypedArray, undefined

JS_DIR = Path(__file__).parent / "js"
NODE = shutil.which("node")
HAVE_JS = NODE is not None and (JS_DIR / "node_modules" / "superjson").is_dir()

if not HAVE_JS:
    if os.environ.get("PYSUPERJSON_REQUIRE_JS") == "1":
        raise RuntimeError("Node and tests/js/node_modules are required (PYSUPERJSON_REQUIRE_JS=1)")
    pytestmark = pytest.mark.skip(reason="node or superjson not installed in tests/js")


def run_js(*args: str, stdin: str | None = None) -> Any:
    assert NODE is not None
    proc = subprocess.run(
        [NODE, str(JS_DIR / "compat.mjs"), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        cwd=JS_DIR,
    )
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def js_fixtures() -> list[dict[str, Any]]:
    return run_js("fixtures", os.environ.get("PYSUPERJSON_RANDOM_CASES", "400"))  # type: ignore[no-any-return]


def test_python_rewrites_javascript_output_byte_for_byte(js_fixtures: list[dict[str, Any]]) -> None:
    expected = run_js("roundtrip", stdin=json.dumps(js_fixtures))
    failures = []
    for case, want in zip(js_fixtures, expected, strict=True):
        sj = SuperJSON(dedupe=case["dedupe"])
        got = sj.stringify(sj.parse(case["text"]))
        if got != want:
            failures.append((case["name"], case["text"], want, got))
    assert not failures, failures[:3]


def test_handpicked_values_read_as_expected(js_fixtures: list[dict[str, Any]]) -> None:
    by_name = {case["name"]: case["text"] for case in js_fixtures}
    sj = SuperJSON()
    assert sj.parse(by_name["date"]) == datetime(2026, 12, 20, 6, 30, 15, 123000, tzinfo=timezone.utc)
    assert sj.parse(by_name["bigints"]) == [1, -123456789012345678901234567890, 0]
    error = sj.parse(by_name["error"])
    assert (
        isinstance(error, JSError)
        and error.name == "TypeError"
        and error.cause == datetime(1970, 1, 1, 0, 0, 0, 5000, tzinfo=timezone.utc)
    )
    cyclic = sj.parse(by_name["cycle"])
    assert cyclic["self"] is cyclic
    shared = sj.parse(by_name["shared"])
    assert shared[0] is shared[2] is shared[1]["y"]
    mapping = sj.parse(by_name["map-object-keys"])
    assert isinstance(mapping, JSMap)
    ((key, value),) = mapping.items()
    assert key == {"z": 1} and isinstance(value, JSSet) and BigInt(1) in value
    assert sj.parse(by_name["url"]) == "https://example.com/a%20b?q=1"
    keys = sj.parse(by_name["keys"])
    assert list(keys) == ["2", "10", "b", "x.y", "a\\b", ""] and keys["x.y"] is undefined


KEYS = ["a", "b", "x.y", "a\\b", "0", "7", "10", "01", "é", "π.π", "", "\\."]
STRINGS = ["", "hello", "a.b", "ü", "😀", "line\nbreak", '"q"', "\u2028"]


def python_value(rnd: random.Random, depth: int, pool: list[Any]) -> Any:
    r = rnd.random()
    if pool and r < 0.08:
        return rnd.choice(pool)
    if depth <= 0 or r < 0.45:
        kind = rnd.randrange(14)
        if kind == 0:
            return rnd.randrange(-1000, 1000)
        if kind == 1:
            return (rnd.random() - 0.5) * 10 ** rnd.randrange(-20, 20)
        if kind == 2:
            return rnd.choice([math.nan, math.inf, -math.inf, -0.0, 0.0, 2**53 - 1, 1e21, 5e-324])
        if kind == 3:
            return rnd.choice(STRINGS)
        if kind == 4:
            return undefined
        if kind == 5:
            return None
        if kind == 6:
            return rnd.random() < 0.5
        if kind == 7:
            return rnd.choice([BigInt(rnd.randrange(10**6)), 2**64 + rnd.randrange(100), -(2**70)])
        if kind == 8:
            base = datetime(1000, 1, 1, tzinfo=timezone.utc)
            return base + timedelta(milliseconds=rnd.randrange(2 * 10**14))
        if kind == 9:
            return rnd.choice([JSRegExp("a.b", "g"), JSRegExp("x\\/y", "i"), JSRegExp("(?:)", "")])
        if kind == 10:
            return URL(rnd.choice(["https://example.com/a%20b?x=1#f", "http://localhost:8080/"]))
        if kind == 11:
            return rnd.choice(
                [
                    TypedArray("Float64Array", [0.1, math.nan, -0.0]),
                    TypedArray("Int16Array", [1, -2, 300]),
                    bytes([0, 255, 7]),
                    TypedArray("BigInt64Array", [BigInt(1), BigInt(-(2**63))]),
                ]
            )
        if kind == 12:
            return rnd.choice(KEYS)
        return 1.5
    kind = rnd.randrange(6)
    value: Any
    if kind == 0:
        value = []
        pool.append(value)
        for _ in range(rnd.randrange(4)):
            value.append(python_value(rnd, depth - 1, pool))
    elif kind in (1, 2):
        value = {}
        pool.append(value)
        for _ in range(rnd.randrange(4)):
            value[rnd.choice(KEYS)] = python_value(rnd, depth - 1, pool)
    elif kind == 3:
        value = JSSet()
        pool.append(value)
        for _ in range(rnd.randrange(4)):
            value.add(python_value(rnd, depth - 1, pool))
    elif kind == 4:
        value = JSMap()
        pool.append(value)
        for _ in range(rnd.randrange(3)):
            value[python_value(rnd, depth - 1, pool)] = python_value(rnd, depth - 1, pool)
    else:
        if rnd.random() < 0.5:
            value = JSError(rnd.choice(STRINGS), rnd.choice(["Error", "TypeError"]))
        else:
            value = JSError(
                rnd.choice(STRINGS), rnd.choice(["Error", "RangeError"]), cause=python_value(rnd, depth - 1, pool)
            )
        pool.append(value)
    return value


def test_javascript_reads_python_output_and_writes_it_back_unchanged() -> None:
    cases = []
    for i in range(int(os.environ.get("PYSUPERJSON_RANDOM_CASES", "400"))):
        rnd = random.Random(i)
        dedupe = i % 5 == 0
        value = python_value(rnd, 4, [])
        cases.append({"dedupe": dedupe, "text": SuperJSON(dedupe=dedupe).stringify(value)})
    js = run_js("roundtrip", stdin=json.dumps(cases))
    failures = []
    unchanged = 0
    for case, out in zip(cases, js, strict=True):
        sj = SuperJSON(dedupe=case["dedupe"])
        # Both sides read the payload and write it again. A few graphs (a set that holds itself
        # inside an error's cause, say) do not survive superjson's own round trip, so the
        # check is that Python and JavaScript agree, not that the text never changes.
        ours = sj.stringify(sj.parse(case["text"]))
        if out is None or out != ours:
            failures.append((case["text"], out, ours))
        unchanged += out == case["text"]
    assert not failures, failures[:3]
    assert unchanged >= len(cases) * 0.95


def test_python_exceptions_and_dates_reach_javascript() -> None:
    try:
        raise ValueError("boom") from KeyError("k")
    except ValueError as exc:
        text = SuperJSON().stringify({"err": exc, "at": datetime(2026, 1, 1, tzinfo=timezone.utc), "n": 2**64})
    out = run_js("roundtrip", stdin=json.dumps([{"dedupe": False, "text": text}]))
    assert out == [text]
