"""Serialize Python values to superjson's JSON format, and read it back.

superjson (https://github.com/flightcontrol-hq/superjson) is the JavaScript
library that lets tRPC, Next.js and Blitz send dates, maps, sets, bigints and
other values that plain JSON loses. ``pysuperjson`` reads and writes the same
format, so a Python service can talk to those apps without losing types.

>>> from datetime import datetime, timezone
>>> import pysuperjson
>>> text = pysuperjson.stringify({"at": datetime(2026, 1, 2, tzinfo=timezone.utc), "ids": {1, 2}})
>>> text
'{"json":{"at":"2026-01-02T00:00:00.000Z","ids":[1,2]},"meta":{"values":{"at":["Date"],"ids":["set"]},"v":1}}'
>>> pysuperjson.parse(text)["at"].year
2026
"""

from __future__ import annotations

from typing import Any, Callable, Optional, Union

from ._core import CustomTransformer, SuperJSON
from ._json import dumps as json_dumps
from ._json import loads as json_loads
from ._types import URL, BigInt, JSError, JSMap, JSRegExp, JSSet, TypedArray, Undefined, undefined

__version__ = "0.1.0"

__all__ = [
    "URL",
    "BigInt",
    "CustomTransformer",
    "JSError",
    "JSMap",
    "JSRegExp",
    "JSSet",
    "SuperJSON",
    "TypedArray",
    "Undefined",
    "allow_error_props",
    "default",
    "deserialize",
    "json_dumps",
    "json_loads",
    "parse",
    "register_class",
    "register_custom",
    "register_symbol",
    "serialize",
    "stringify",
    "undefined",
]

default = SuperJSON()
"""The shared instance the module-level functions use."""


def serialize(value: Any) -> dict[str, Any]:
    """Turn ``value`` into a ``{"json": ..., "meta": ...}`` payload."""
    return default.serialize(value)


def deserialize(payload: dict[str, Any], *, in_place: bool = False) -> Any:
    """Rebuild a value from a ``{"json": ..., "meta": ...}`` payload."""
    return default.deserialize(payload, in_place=in_place)


def stringify(value: Any) -> str:
    """Serialize to a JSON string, byte for byte what superjson's ``stringify`` writes."""
    return default.stringify(value)


def parse(text: Union[str, bytes]) -> Any:
    """Read a JSON string written by superjson's ``stringify``."""
    return default.parse(text)


def register_class(cls: type, identifier: Optional[str] = None, *, allow_props: Optional[list[str]] = None) -> None:
    """Register a class on the default instance. See :meth:`SuperJSON.register_class`."""
    default.register_class(cls, identifier, allow_props=allow_props)


def register_symbol(value: Any, identifier: str) -> None:
    """Register a sentinel on the default instance. See :meth:`SuperJSON.register_symbol`."""
    default.register_symbol(value, identifier)


def register_custom(
    name: str,
    is_applicable: Callable[[Any], bool],
    serialize: Callable[[Any], Any],
    deserialize: Callable[[Any], Any],
) -> None:
    """Register a custom type on the default instance. See :meth:`SuperJSON.register_custom`."""
    default.register_custom(name, is_applicable, serialize, deserialize)


def allow_error_props(*props: str) -> None:
    """Send more exception attributes from the default instance."""
    default.allow_error_props(*props)
