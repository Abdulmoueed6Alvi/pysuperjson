"""JSON text exactly as JavaScript's ``JSON.stringify`` / ``JSON.parse`` see it."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from ._types import MAX_SAFE_INTEGER, URL, undefined

__all__ = ["dumps", "js_number", "loads"]

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")
_encode_string = json.JSONEncoder(ensure_ascii=False).encode


def js_number(value: float) -> str:
    """Format a float the way JavaScript's ``Number#toString`` does."""
    if value != value or math.isinf(value):
        return "null"
    if value == 0:
        return "0"
    sign = "-" if value < 0 else ""
    text = repr(abs(value))
    if "e" in text:
        mantissa, exp_text = text.split("e")
        exponent = int(exp_text)
    else:
        mantissa, exponent = text, 0
    if "." in mantissa:
        whole, frac = mantissa.split(".")
    else:
        whole, frac = mantissa, ""
    if frac == "0":
        frac = ""
    digits = whole + frac
    point = len(whole) + exponent
    stripped = digits.lstrip("0")
    point -= len(digits) - len(stripped)
    digits = stripped.rstrip("0") or "0"
    k, n = len(digits), point
    if k <= n <= 21:
        out = digits + "0" * (n - k)
    elif 0 < n <= 21:
        out = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        out = "0." + "0" * (-n) + digits
    else:
        e = n - 1
        out = digits[0] + ("." + digits[1:] if k > 1 else "") + "e" + ("+" if e > 0 else "-") + str(abs(e))
    return sign + out


def _string(value: str) -> str:
    text: str = _encode_string(value)
    if _LONE_SURROGATE.search(text):
        text = _LONE_SURROGATE.sub(lambda m: f"\\u{ord(m.group()):04x}", text)
    return text


def dumps(value: Any) -> str:
    """Serialize plain JSON data (dict, list, str, int, float, bool, None) like ``JSON.stringify``.

    Dicts are written in their own order, so pass them already in JavaScript
    key order. ``undefined`` is left out of dicts and written as ``null`` in
    lists, as in JavaScript.
    """
    parts: list[str] = []
    _write(value, parts)
    return "".join(parts)


def _write(value: Any, out: list[str]) -> None:
    if value is None or value is undefined:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(_string(str(value) if isinstance(value, URL) else value))
    elif isinstance(value, int):
        out.append(str(int(value)))
    elif isinstance(value, float):
        out.append(js_number(value))
    elif isinstance(value, (list, tuple)):
        out.append("[")
        for i, item in enumerate(value):
            if i:
                out.append(",")
            _write(item, out)
        out.append("]")
    elif isinstance(value, dict):
        out.append("{")
        first = True
        for key, item in value.items():
            if item is undefined:
                continue
            if not first:
                out.append(",")
            first = False
            out.append(_string(key if isinstance(key, str) else str(key)))
            out.append(":")
            _write(item, out)
        out.append("}")
    else:
        raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _parse_int(text: str) -> Any:
    number = int(text)
    if -MAX_SAFE_INTEGER <= number <= MAX_SAFE_INTEGER:
        return number
    return float(number)


def _parse_constant(name: str) -> Any:
    raise ValueError(f"invalid JSON: {name}")


def loads(text: str | bytes) -> Any:
    """Parse JSON the way ``JSON.parse`` does: integers too big for a JavaScript number become floats."""
    return json.loads(text, parse_int=_parse_int, parse_constant=_parse_constant)
