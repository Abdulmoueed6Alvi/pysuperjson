"""Annotation paths: dotted keys with ``\\.`` and ``\\\\`` escapes, and deep get/set along them."""

from __future__ import annotations

from typing import Any, Callable

from ._types import JSError, JSMap, JSSet, undefined

__all__ = ["escape_key", "get_deep", "parse_path", "set_deep", "stringify_path", "walk_deep"]


def escape_key(key: str) -> str:
    if "\\" not in key and "." not in key:
        return key
    return key.replace("\\", "\\\\").replace(".", "\\.")


def stringify_path(path: list[str]) -> str:
    return ".".join(escape_key(str(p)) for p in path)


def parse_path(text: str, legacy_paths: bool) -> list[str]:
    if "\\" not in text:
        return text.split(".")
    result: list[str] = []
    segment = ""
    i = 0
    n = len(text)
    while i < n:
        char = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if not legacy_paths and char == "\\":
            if nxt == "\\":
                segment += "\\"
                i += 2
                continue
            if nxt != ".":
                raise ValueError("invalid path")
        if char == "\\" and nxt == ".":
            segment += "."
            i += 2
            continue
        if char == ".":
            result.append(segment)
            segment = ""
            i += 1
            continue
        segment += char
        i += 1
    result.append(segment)
    return result


def _validate(path: list[str]) -> None:
    for key in ("__proto__", "prototype", "constructor"):
        if key in path:
            raise ValueError(f"{key} is not allowed as a property")


def _js_index(key: Any) -> Any:
    """``+key`` as an array index, or ``undefined`` when it is not one."""
    text = str(key).strip()
    if text == "":
        return 0
    try:
        number = float(text)
    except ValueError:
        return undefined
    if number != number or number != int(number) or number < 0:
        return undefined
    return int(number)


def _index_get(container: list[Any], key: Any) -> Any:
    index = _js_index(key)
    if index is undefined or index >= len(container):
        return undefined
    return container[index]


def _nth_number(key: Any) -> int:
    index = _js_index(key)
    if index is undefined:
        raise IndexError("index out of bounds")
    return int(index)


def _attribute(obj: Any, key: str) -> Any:
    """``obj[key]`` for any other object: its attribute (an error's ``cause``, an instance's field)."""
    if not isinstance(key, str) or key.startswith("_") or not key.isidentifier():
        return undefined
    if isinstance(obj, JSError):
        if key == "cause":
            return obj.cause if obj.has_cause else undefined
        if key in obj.props:
            return obj.props[key]
    return getattr(obj, key, undefined)


def _is_plain_object(value: Any) -> bool:
    return type(value) is dict


def get_deep(obj: Any, path: list[str]) -> Any:
    _validate(path)
    i = 0
    while i < len(path):
        key = path[i]
        if isinstance(obj, JSSet):
            obj = obj._nth(_nth_number(key))
        elif isinstance(obj, JSMap):
            row = _nth_number(key)
            i += 1
            selector = path[i] if i < len(path) else ""
            key_of_row = obj._nth_key(row)
            obj = key_of_row if _js_index(selector) == 0 else obj.get(key_of_row, undefined)
        elif isinstance(obj, list):
            obj = _index_get(obj, key)
        elif isinstance(obj, dict):
            obj = obj.get(key, undefined)
        elif obj is None or obj is undefined:
            raise TypeError(f"cannot read {key!r} of {obj!r}")
        else:
            obj = _attribute(obj, key)
        i += 1
    return obj


def _walk(parent: Any, path: list[str]) -> tuple[Any, int]:
    i = 0
    while i < len(path) - 1:
        key = path[i]
        if isinstance(parent, JSSet):
            parent = parent._nth(_nth_number(key))
        elif isinstance(parent, JSMap):
            if i == len(path) - 2:
                break
            row = _nth_number(key)
            i += 1
            key_of_row = parent._nth_key(row)
            parent = key_of_row if _js_index(path[i]) == 0 else parent.get(key_of_row, undefined)
        elif isinstance(parent, list):
            parent = _index_get(parent, key)
        elif _is_plain_object(parent):
            parent = parent.get(key, undefined)
        i += 1
    return parent, i


def walk_deep(obj: Any, path: list[str]) -> tuple[Any, list[str]]:
    _validate(path)
    parent, rest = _walk(obj, path)
    return parent, path[rest:]


def set_deep(obj: Any, path: list[str], mapper: Callable[[Any], Any]) -> Any:
    _validate(path)
    if not path:
        return mapper(obj)
    parent, _ = _walk(obj, path)
    last = path[-1]
    if isinstance(parent, list):
        index = _js_index(last)
        if index is not undefined:
            if index >= len(parent):
                parent.extend([undefined] * (index + 1 - len(parent)))
            parent[index] = mapper(parent[index])
    elif _is_plain_object(parent):
        parent[last] = mapper(parent.get(last, undefined))
    elif isinstance(parent, JSSet):
        index = _nth_number(last)
        old = parent._nth(index)
        new = mapper(old)
        if new is not old:
            parent._replace(index, new)
    elif isinstance(parent, JSMap):
        row = _nth_number(path[-2])
        key_of_row = parent._nth_key(row)
        if _js_index(last) == 0:
            new_key = mapper(key_of_row)
            if new_key is not key_of_row:
                parent._replace_key(key_of_row, new_key)
        else:
            parent[key_of_row] = mapper(parent.get(key_of_row, undefined))
    return obj
