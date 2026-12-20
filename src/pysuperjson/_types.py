"""Python stand-ins for JavaScript values that JSON cannot carry."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, MutableMapping, MutableSet
from typing import Any, Optional

__all__ = [
    "MAX_SAFE_INTEGER",
    "BigInt",
    "JSError",
    "JSMap",
    "JSRegExp",
    "JSSet",
    "TypedArray",
    "URL",
    "Undefined",
    "undefined",
]

MAX_SAFE_INTEGER = 2**53 - 1


class Undefined:
    """JavaScript's ``undefined``. Use the :data:`undefined` singleton."""

    _instance: Optional[Undefined] = None

    def __new__(cls) -> Undefined:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "undefined"

    def __bool__(self) -> bool:
        return False

    def __reduce__(self) -> str:
        return "undefined"


undefined = Undefined()
"""The one ``undefined`` value. ``None`` stands for ``null``."""


class BigInt(int):
    """An ``int`` that is always sent as a JavaScript ``bigint``.

    Plain ``int`` values outside JavaScript's safe range (about 9e15) are sent
    as bigints too, so no precision is lost. Bigints read from a payload come
    back as ``BigInt``, so a round trip keeps their type.
    """

    def __repr__(self) -> str:
        return f"BigInt({int(self)})"


class URL(str):
    """A ``str`` that is sent as a JavaScript ``URL`` object."""

    def __repr__(self) -> str:
        return f"URL({str.__repr__(self)})"


class JSRegExp:
    """A JavaScript regular expression: its ``source`` and ``flags``.

    ``to_pattern()`` compiles it with Python's :mod:`re` (best effort: the
    ``i``, ``m`` and ``s`` flags carry over, the syntax is not translated).
    """

    __slots__ = ("flags", "source")

    def __init__(self, source: str, flags: str = "") -> None:
        self.source = source
        self.flags = flags

    @classmethod
    def from_pattern(cls, pattern: re.Pattern[str]) -> JSRegExp:
        """Make a ``JSRegExp`` from a compiled Python pattern."""
        flags = ""
        if pattern.flags & re.IGNORECASE:
            flags += "i"
        if pattern.flags & re.MULTILINE:
            flags += "m"
        if pattern.flags & re.DOTALL:
            flags += "s"
        return cls(_escape_slashes(pattern.pattern) or "(?:)", flags)

    @classmethod
    def parse(cls, literal: str) -> JSRegExp:
        """Read a ``/source/flags`` literal, as ``String(regexp)`` writes it."""
        last = literal.rfind("/")
        return cls(literal[1:last], literal[last + 1 :])

    def to_pattern(self) -> re.Pattern[str]:
        flags = 0
        if "i" in self.flags:
            flags |= re.IGNORECASE
        if "m" in self.flags:
            flags |= re.MULTILINE
        if "s" in self.flags:
            flags |= re.DOTALL
        source = "" if self.source == "(?:)" else self.source
        return re.compile(source, flags)

    def __str__(self) -> str:
        return f"/{self.source}/{self.flags}"

    def __repr__(self) -> str:
        return f"JSRegExp({self.source!r}, {self.flags!r})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, JSRegExp) and (self.source, self.flags) == (other.source, other.flags)

    def __hash__(self) -> int:
        return hash((self.source, self.flags))


def _escape_slashes(source: str) -> str:
    out = []
    escaped = False
    in_class = False
    for ch in source:
        if escaped:
            out.append(ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
        elif ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            out.append("\\")
        out.append(ch)
    return "".join(out)


_MISSING: Any = object()


class JSError(Exception):
    """A JavaScript ``Error`` read from a payload.

    ``name`` and ``message`` are always set. ``cause`` is set when the error
    had one (``has_cause`` tells), ``stack`` when the sender allowed it, and
    any other allowed property is in ``props``.
    """

    def __init__(
        self,
        message: str = "",
        name: str = "Error",
        *,
        cause: Any = _MISSING,
        stack: Any = undefined,
        props: Optional[Mapping[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.name = name
        self.message = message
        self.has_cause = cause is not _MISSING
        self.cause = cause if self.has_cause else None
        if self.has_cause and isinstance(cause, BaseException):
            self.__cause__ = cause
        self.stack = stack
        self.props: dict[str, Any] = dict(props or {})

    def __str__(self) -> str:
        return f"{self.name}: {self.message}" if self.message else self.name

    def __repr__(self) -> str:
        return f"JSError({self.message!r}, name={self.name!r})"


def _same_value_zero_key(value: Any) -> tuple[Any, ...]:
    """A dict key that compares the way JavaScript's Map and Set compare.

    Strings, numbers, booleans, null, undefined and bigints compare by value
    (NaN equals NaN, -0 equals 0); everything else compares by identity.
    """
    t = type(value)
    if t is str:
        return ("s", value)
    if t is bool:
        return ("b", value)
    if t is int:
        if -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            return ("n", value)
        return ("big", value)
    if t is float:
        if value != value:
            return ("nan",)
        return ("n", value)
    if t is BigInt:
        return ("big", int(value))
    if value is None:
        return ("null",)
    if value is undefined:
        return ("undefined",)
    return ("id", id(value))


class JSMap(MutableMapping[Any, Any]):
    """An ordered map with JavaScript ``Map`` semantics.

    Keys may be any value, including dicts and lists. Strings, numbers,
    booleans, ``None`` and bigints match by value; other keys match by
    identity, as in JavaScript.
    """

    __slots__ = ("_index", "_keys", "_values")

    def __init__(self, items: Optional[Iterable[Any]] = None) -> None:
        self._keys: list[Any] = []
        self._values: list[Any] = []
        self._index: dict[tuple[Any, ...], int] = {}
        if items is not None:
            pairs = items.items() if isinstance(items, Mapping) else items
            for key, value in pairs:
                self[key] = value

    def __getitem__(self, key: Any) -> Any:
        return self._values[self._index[_same_value_zero_key(key)]]

    def __setitem__(self, key: Any, value: Any) -> None:
        if type(key) is float and key == 0:
            key = 0.0  # JavaScript stores a -0 key as +0
        k = _same_value_zero_key(key)
        position = self._index.get(k)
        if position is None:
            self._index[k] = len(self._keys)
            self._keys.append(key)
            self._values.append(value)
        else:
            self._values[position] = value

    def __delitem__(self, key: Any) -> None:
        position = self._index.pop(_same_value_zero_key(key))
        del self._keys[position]
        del self._values[position]
        for k, p in self._index.items():
            if p > position:
                self._index[k] = p - 1

    def __contains__(self, key: object) -> bool:
        return _same_value_zero_key(key) in self._index

    def __iter__(self) -> Iterator[Any]:
        return iter(list(self._keys))

    def __len__(self) -> int:
        return len(self._keys)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Mapping) or len(other) != len(self):
            return False
        if isinstance(other, JSMap):
            return all(k in other and other[k] == v for k, v in self.items())
        try:
            return all(k in other and other[k] == v for k, v in self.items())
        except TypeError:
            return False

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        inner = ", ".join(f"({k!r}, {v!r})" for k, v in zip(self._keys, self._values, strict=True))
        return f"JSMap([{inner}])"

    def entries(self) -> list[list[Any]]:
        return [[k, v] for k, v in zip(self._keys, self._values, strict=True)]

    def _nth_key(self, n: int) -> Any:
        if n > len(self._keys):
            raise IndexError("index out of bounds")
        return self._keys[n] if n < len(self._keys) else undefined

    def _replace_key(self, old: Any, new: Any) -> None:
        pairs = [(new if k is old else k, v) for k, v in zip(self._keys, self._values, strict=True)]
        self.clear()
        for k, v in pairs:
            self[k] = v

    def clear(self) -> None:
        self._keys.clear()
        self._values.clear()
        self._index.clear()


class JSSet(MutableSet[Any]):
    """An ordered set with JavaScript ``Set`` semantics (see :class:`JSMap`)."""

    __slots__ = ("_index", "_items")

    def __init__(self, items: Optional[Iterable[Any]] = None) -> None:
        self._items: list[Any] = []
        self._index: dict[tuple[Any, ...], int] = {}
        if items is not None:
            for item in items:
                self.add(item)

    def add(self, value: Any) -> None:
        if type(value) is float and value == 0:
            value = 0.0  # JavaScript stores -0 as +0
        k = _same_value_zero_key(value)
        if k not in self._index:
            self._index[k] = len(self._items)
            self._items.append(value)

    def discard(self, value: Any) -> None:
        position = self._index.pop(_same_value_zero_key(value), None)
        if position is None:
            return
        del self._items[position]
        for k, p in self._index.items():
            if p > position:
                self._index[k] = p - 1

    def __contains__(self, value: object) -> bool:
        return _same_value_zero_key(value) in self._index

    def __iter__(self) -> Iterator[Any]:
        return iter(list(self._items))

    def __len__(self) -> int:
        return len(self._items)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, (JSSet, set, frozenset)) or len(other) != len(self):
            return False
        try:
            return all(item in other for item in self._items)
        except TypeError:
            return False

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"JSSet({self._items!r})"

    def _nth(self, n: int) -> Any:
        if n > len(self._items):
            raise IndexError("index out of bounds")
        return self._items[n] if n < len(self._items) else undefined

    def _replace(self, index: int, value: Any) -> None:
        items = list(self._items)
        if index >= len(items):
            items.extend([undefined] * (index + 1 - len(items)))
        items[index] = value
        self.clear()
        for item in items:
            self.add(item)

    def clear(self) -> None:
        self._items.clear()
        self._index.clear()


TYPED_ARRAY_KINDS = (
    "Int8Array",
    "Uint8Array",
    "Uint8ClampedArray",
    "Int16Array",
    "Uint16Array",
    "Int32Array",
    "Uint32Array",
    "Float32Array",
    "Float64Array",
    "BigInt64Array",
    "BigUint64Array",
)


class TypedArray(list[Any]):
    """A JavaScript typed array: a list of numbers plus its ``kind``.

    ``kind`` is the constructor name, such as ``"Float32Array"``. A
    ``Uint8Array`` is read back as :class:`bytes` instead.
    """

    def __init__(self, kind: str, values: Iterable[Any] = ()) -> None:
        if kind not in TYPED_ARRAY_KINDS:
            raise ValueError(f"unknown typed array kind: {kind!r}")
        super().__init__(values)
        self.kind = kind

    def __repr__(self) -> str:
        return f"TypedArray({self.kind!r}, {list.__repr__(self)})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, TypedArray):
            return self.kind == other.kind and list.__eq__(self, other)
        return False

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    __hash__ = None
