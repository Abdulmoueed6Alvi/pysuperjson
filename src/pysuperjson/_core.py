"""The SuperJSON serializer: a Python port of superjson 2.2 (https://github.com/flightcontrol-hq/superjson)."""

from __future__ import annotations

import array
import dataclasses
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional, Union

from . import _json
from ._paths import escape_key, get_deep, parse_path, set_deep, stringify_path, walk_deep
from ._types import (
    MAX_SAFE_INTEGER,
    TYPED_ARRAY_KINDS,
    URL,
    BigInt,
    JSError,
    JSMap,
    JSRegExp,
    JSSet,
    TypedArray,
    Undefined,
    undefined,
)

__all__ = ["CustomTransformer", "SuperJSON"]

TypeAnnotation = Union[str, list[str]]
_FORBIDDEN_KEYS = ("__proto__", "constructor", "prototype")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_ISO_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{3})Z$")
_ARRAY_TYPECODES: dict[str, str] = {
    "b": "Int8Array",
    "B": "Uint8Array",
    "h": "Int16Array",
    "H": "Uint16Array",
    "f": "Float32Array",
    "d": "Float64Array",
    "q": "BigInt64Array",
    "Q": "BigUint64Array",
}


@dataclasses.dataclass(frozen=True)
class CustomTransformer:
    """A custom rule registered with :meth:`SuperJSON.register_custom`."""

    name: str
    is_applicable: Callable[[Any], bool]
    serialize: Callable[[Any], Any]
    deserialize: Callable[[Any], Any]


class _PathNode:
    __slots__ = ("key", "parent")

    def __init__(self, parent: Optional[_PathNode], key: Optional[str]) -> None:
        self.parent = parent
        self.key = key


class _Seen(_PathNode):
    __slots__ = ("annotations", "done", "more", "value")

    def __init__(self, parent: Optional[_PathNode], key: Optional[str]) -> None:
        super().__init__(parent, key)
        self.more: Optional[list[_PathNode]] = None
        self.done = False
        self.value: Any = None
        self.annotations: Any = None


class _Pending:
    """An annotation record not yet flattened into ``{"a.b": tree}`` form."""

    __slots__ = ("indices", "rest")

    def __init__(self) -> None:
        self.indices: list[Any] = []
        self.rest: list[Any] = []


class _Context:
    __slots__ = ("annotations", "dedupe", "keep", "seen")

    def __init__(self, dedupe: bool) -> None:
        self.dedupe = dedupe
        self.seen: dict[Any, _Seen] = {}
        self.keep: list[Any] = []
        self.annotations: Any = None


def _to_path(node: Optional[_PathNode]) -> list[str]:
    path: list[str] = []
    while node is not None:
        if node.key is not None:
            path.append(node.key)
        node = node.parent
    path.reverse()
    return path


def _is_array_index(key: str) -> bool:
    length = len(key)
    if length == 0 or length > 10 or not all("0" <= c <= "9" for c in key):
        return False
    if key[0] == "0":
        return length == 1
    return length < 10 or int(key) < 4294967295


def js_key_order(keys: list[str]) -> list[str]:
    """Keys in the order JavaScript's ``Object.keys`` gives them: array indices first, ascending."""
    indices = [k for k in keys if _is_array_index(k)]
    if not indices:
        return keys
    indices.sort(key=int)
    return indices + [k for k in keys if not _is_array_index(k)]


def _materialize(pending: _Pending, prefix: str, out: dict[str, Any]) -> dict[str, Any]:
    for i in range(0, len(pending.indices), 2):
        out[prefix + pending.indices[i]] = pending.indices[i + 1]
    for i in range(0, len(pending.rest), 2):
        value = pending.rest[i + 1]
        if isinstance(value, _Pending):
            _materialize(value, prefix + pending.rest[i], out)
        else:
            out[prefix + pending.rest[i]] = value
    return out


def _to_record(annotations: Any) -> Any:
    return _materialize(annotations, "", {}) if isinstance(annotations, _Pending) else annotations


def _is_plain_dict(value: Any) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) for k in value)


def _is_plain_container(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return not isinstance(value, TypedArray)
    return _is_plain_dict(value)


def _date_to_iso(value: date) -> str:
    if isinstance(value, datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        moment = moment.astimezone(timezone.utc)
    else:
        moment = datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    ms = moment.microsecond // 1000
    return f"{moment.year:04d}-{moment.month:02d}-{moment.day:02d}T{moment:%H:%M:%S}.{ms:03d}Z"


def _parse_date(value: Any) -> Optional[datetime]:
    """``new Date(value)`` for the ISO strings superjson writes. Unreadable dates become ``None``."""
    if not isinstance(value, str):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            try:
                return _EPOCH + timedelta(milliseconds=value)
            except OverflowError:
                return None
        return None
    match = _ISO_RE.match(value)
    if match:
        year, month, day, hour, minute, second, ms = (int(g) for g in match.groups())
        try:
            return datetime(year, month, day, hour, minute, second, ms * 1000, tzinfo=timezone.utc)
        except ValueError:
            return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        # ISO date-only strings are UTC in JavaScript; date-time strings are local time.
        # Local time has no meaning here, so both are read as UTC.
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _float_to_special(value: float) -> Optional[str]:
    if value != value:
        return "NaN"
    if value == math.inf:
        return "Infinity"
    if value == -math.inf:
        return "-Infinity"
    if value == 0 and math.copysign(1.0, value) < 0:
        return "-0"
    return None


def _number(value: Any) -> Any:
    """JavaScript's ``Number(value)`` for the strings superjson writes."""
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return 0
        try:
            return float(text)
        except ValueError:
            return math.nan
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return value
    return math.nan


def _typed_array_out(value: Any) -> tuple[str, list[Any]]:
    if isinstance(value, TypedArray):
        kind, items = value.kind, list(value)
    elif isinstance(value, (bytes, bytearray, memoryview)):
        kind, items = "Uint8Array", list(bytes(value))
    else:
        code = value.typecode
        if code in ("i", "l"):
            kind = "Int32Array" if value.itemsize == 4 else "BigInt64Array"
        elif code in ("I", "L"):
            kind = "Uint32Array" if value.itemsize == 4 else "BigUint64Array"
        elif code in _ARRAY_TYPECODES:
            kind = _ARRAY_TYPECODES[code]
        else:
            raise TypeError(f"array typecode {code!r} has no JavaScript typed array")
        items = value.tolist()
    out: list[Any] = []
    for n in items:
        if kind.startswith("Big"):
            out.append(str(int(n)))
        elif isinstance(n, float):
            special = _float_to_special(n)
            out.append(special if special is not None else n)
        else:
            out.append(n)
    return kind, out


def _typed_array_in(values: list[Any], kind: str) -> Any:
    if kind not in TYPED_ARRAY_KINDS:
        raise ValueError("Trying to deserialize unknown typed array")
    if kind.startswith("Big"):
        return TypedArray(kind, (BigInt(int(v)) for v in values))
    converted = [_number(v) if isinstance(v, str) else v for v in values]
    if kind == "Uint8Array":
        return bytes(int(v) & 0xFF for v in converted)
    if kind.startswith("Float"):
        converted = [float(v) for v in converted]
    return TypedArray(kind, converted)


def _is_typed_array(value: Any) -> bool:
    return isinstance(value, (TypedArray, bytes, bytearray, memoryview, array.array))


class _Registry:
    def __init__(self) -> None:
        self.by_id: dict[str, Any] = {}
        self.by_value: dict[int, str] = {}
        self.values: list[Any] = []

    def register(self, value: Any, identifier: str) -> None:
        if id(value) in self.by_value:
            return
        self.by_id[identifier] = value
        self.by_value[id(value)] = identifier
        self.values.append(value)

    def identifier(self, value: Any) -> Optional[str]:
        return self.by_value.get(id(value))

    def __len__(self) -> int:
        return len(self.by_value)


class SuperJSON:
    """A serializer with its own registered classes, symbols and custom types.

    The module-level functions use a shared default instance.

    ``dedupe=True`` writes an object that appears several times only once and
    puts ``null`` in its other places (superjson's ``dedupe`` option).
    """

    def __init__(self, *, dedupe: bool = False) -> None:
        self.dedupe = dedupe
        self._classes = _Registry()
        self._class_props: dict[int, list[str]] = {}
        self._symbols = _Registry()
        self._custom: dict[str, CustomTransformer] = {}
        self.allowed_error_props: list[str] = []

    # ------------------------------------------------------------------ registration

    def register_class(
        self, cls: type, identifier: Optional[str] = None, *, allow_props: Optional[list[str]] = None
    ) -> None:
        """Send instances of ``cls`` as ``["class", identifier]`` and rebuild them on the way back.

        ``identifier`` defaults to the class name, as in JavaScript. With
        ``allow_props`` only those attributes are sent.
        """
        if allow_props is not None:
            self._class_props[id(cls)] = list(allow_props)
        self._classes.register(cls, identifier or cls.__name__)

    def register_symbol(self, value: Any, identifier: str) -> None:
        """Send ``value`` (any sentinel object) as ``["symbol", identifier]``.

        Its JSON value is ``value.description`` when it has one, else ``null``.
        """
        self._symbols.register(value, identifier)

    def register_custom(
        self,
        name: str,
        is_applicable: Callable[[Any], bool],
        serialize: Callable[[Any], Any],
        deserialize: Callable[[Any], Any],
    ) -> None:
        """Add a rule for values ``is_applicable`` accepts; sent as ``["custom", name]``."""
        self._custom[name] = CustomTransformer(name, is_applicable, serialize, deserialize)

    def allow_error_props(self, *props: str) -> None:
        """Also send these attributes of exceptions (``name`` and ``message`` are always sent)."""
        self.allowed_error_props.extend(props)

    # ------------------------------------------------------------------ public API

    def serialize(self, value: Any) -> dict[str, Any]:
        """Turn ``value`` into ``{"json": ..., "meta": ...}``, ready for :func:`json.dumps`-like output."""
        ctx = _Context(self.dedupe)
        transformed = self._walk(value, ctx, None, None)
        result: dict[str, Any] = {"json": transformed}
        meta: dict[str, Any] = {}
        annotations = _to_record(ctx.annotations)
        if annotations is not None:
            meta["values"] = annotations
        identities = [seen for seen in ctx.seen.values() if seen.more]
        equalities = self._equality_annotations(identities)
        if equalities is not None:
            meta["referentialEqualities"] = equalities
        if meta:
            meta["v"] = 1
            result["meta"] = meta
        return result

    def deserialize(self, payload: dict[str, Any], *, in_place: bool = False) -> Any:
        """Rebuild the value from a ``{"json": ..., "meta": ...}`` payload."""
        plain = payload.get("json")
        meta = payload.get("meta")
        result = plain if in_place else _copy(plain)
        if isinstance(meta, dict):
            version = meta.get("v", 0) or 0
            legacy = version < 1
            if meta.get("values") is not None:
                result = self._apply_values(result, meta["values"], legacy)
            if meta.get("referentialEqualities") is not None:
                result = _apply_equalities(result, meta["referentialEqualities"], legacy)
        return result

    def stringify(self, value: Any) -> str:
        """``serialize`` to a JSON string, byte for byte what superjson writes."""
        return _json.dumps(self.serialize(value))

    def parse(self, text: Union[str, bytes]) -> Any:
        """Rebuild the value from a JSON string written by superjson (or :meth:`stringify`)."""
        return self.deserialize(_json.loads(text), in_place=True)

    # ------------------------------------------------------------------ serializing

    def _identity_key(self, value: Any) -> Any:
        """How the walk recognizes a value seen before, or ``None`` for values it never tracks."""
        t = type(value)
        if value is None or value is undefined or t is bool or t is str or t is tuple or t is frozenset:
            return None
        if t is float:
            return ("nan",) if value != value else None
        if t is BigInt:
            return ("big", int(value))
        if t is int:
            return None if -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER else ("big", value)
        if isinstance(value, (str, bytes, re.Pattern)):
            return None
        return ("id", id(value))

    def _registered_class(self, value: Any) -> Optional[str]:
        if len(self._classes) == 0:
            return None
        return self._classes.identifier(type(value))

    def _is_deep(self, value: Any) -> bool:
        return (
            _is_plain_container(value)
            or isinstance(value, (list, tuple, dict, JSMap, JSSet, set, frozenset, BaseException))
            and not isinstance(value, TypedArray)
            or self._registered_class(value) is not None
            or (dataclasses.is_dataclass(value) and not isinstance(value, type))
        )

    def _transform_registered(self, value: Any) -> Optional[tuple[Any, TypeAnnotation]]:
        identifier = self._registered_class(value)
        if identifier is not None:
            cls = type(value)
            props = self._class_props.get(id(cls))
            if props is not None:
                return {p: getattr(value, p, undefined) for p in props}, ["class", identifier]
            return _object_fields(value), ["class", identifier]
        if len(self._symbols):
            symbol = self._symbols.identifier(value)
            if symbol is not None:
                description = getattr(value, "description", None)
                return description, ["symbol", symbol]
        for transformer in self._custom.values():
            if transformer.is_applicable(value):
                return transformer.serialize(value), ["custom", transformer.name]
        return None

    def _transform(self, value: Any) -> Optional[tuple[Any, TypeAnnotation]]:
        registered = self._transform_registered(value)
        if registered is not None:
            return registered
        t = type(value)
        if value is undefined:
            return None, "undefined"
        if value is None or t is bool or t is str:
            return None
        if t is BigInt:
            return str(int(value)), "bigint"
        if t is int:
            return None if -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER else (str(value), "bigint")
        if t is float:
            special = _float_to_special(value)
            return None if special is None else (special, "number")
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return self._transform(int(value))
        if isinstance(value, float):
            return self._transform(float(value))
        if isinstance(value, URL):
            return str(value), "URL"
        if isinstance(value, str):
            return None
        if _is_typed_array(value):
            kind, items = _typed_array_out(value)
            return items, ["typed-array", kind]
        if isinstance(value, date):
            return _date_to_iso(value), "Date"
        if isinstance(value, BaseException):
            return self._error_to_plain(value), "Error"
        if isinstance(value, JSRegExp):
            return str(value), "regexp"
        if isinstance(value, re.Pattern):
            return str(JSRegExp.from_pattern(value)), "regexp"
        if isinstance(value, (JSSet, set, frozenset)):
            return list(value), "set"
        if isinstance(value, JSMap):
            return value.entries(), "map"
        if isinstance(value, dict):
            return [[k, v] for k, v in value.items()], "map"
        return None

    def _error_to_plain(self, error: BaseException) -> dict[str, Any]:
        if isinstance(error, JSError):
            base: dict[str, Any] = {"name": error.name, "message": error.message}
            if error.has_cause:
                base["cause"] = error.cause
        else:
            base = {"name": type(error).__name__, "message": str(error)}
            if error.__cause__ is not None:
                base["cause"] = error.__cause__
        for prop in self.allowed_error_props:
            if isinstance(error, JSError) and prop in error.props:
                base[prop] = error.props[prop]
            elif isinstance(error, JSError) and prop == "stack":
                base[prop] = error.stack
            else:
                base[prop] = getattr(error, prop, undefined)
        return base

    def _walk(self, value: Any, ctx: _Context, parent: Optional[_PathNode], key: Optional[str]) -> Any:
        identity = self._identity_key(value)
        seen: Optional[_Seen] = None
        if identity is not None:
            seen = ctx.seen.get(identity)
            if seen is not None:
                if seen.more is None:
                    seen.more = []
                seen.more.append(_PathNode(parent, key))
                if seen.done:
                    if ctx.dedupe:
                        ctx.annotations = None
                        return None
                    ctx.annotations = seen.annotations
                    return seen.value
                ctx.annotations = None
                return None if self._is_deep(value) else self._leaf(value, ctx, seen)
            seen = _Seen(parent, key)
            ctx.seen[identity] = seen
            ctx.keep.append(value)
            parent = seen

        plain_container = _is_plain_container(value)
        if not plain_container and not self._is_deep(value):
            return self._leaf(value, ctx, seen)
        if identity is None and key is not None:
            parent = _PathNode(parent, key)

        result = self._transform_registered(value) if plain_container else self._transform(value)
        if result is None and not plain_container:
            if dataclasses.is_dataclass(value):
                transformed: Any = _object_fields(value)
            else:
                transformed = value
        else:
            transformed = result[0] if result is not None else value

        inner: Optional[_Pending] = None
        if isinstance(transformed, (list, tuple)):
            items: list[tuple[str, Any]] = [(str(i), v) for i, v in enumerate(transformed)]
            out: Any = []
        elif isinstance(transformed, dict):
            for k in transformed:
                if not isinstance(k, str):
                    raise TypeError(f"object keys must be strings, got {type(k).__name__}")
            items = [(k, transformed[k]) for k in js_key_order(list(transformed))]
            out = {}
        else:
            # A custom rule turned a container into a single value.
            return self._finish(ctx, seen, transformed, [result[1]] if result else None)

        for index, item in items:
            if index in _FORBIDDEN_KEYS:
                raise ValueError(
                    f"Detected property {index}. This is a prototype pollution risk, please remove it from your object."
                )
            walked = self._walk(item, ctx, parent, index)
            if isinstance(out, list):
                out.append(walked)
            else:
                out[index] = walked
            child = ctx.annotations
            if child is not None:
                if inner is None:
                    inner = _Pending()
                escaped = escape_key(index)
                if isinstance(child, _Pending):
                    inner.rest.extend((escaped + ".", child))
                elif _is_array_index(escaped):
                    inner.indices.extend((escaped, child))
                else:
                    inner.rest.extend((escaped, child))

        annotations: Any
        if inner is not None:
            annotations = [result[1], _materialize(inner, "", {})] if result is not None else inner
        else:
            annotations = [result[1]] if result is not None else None
        return self._finish(ctx, seen, out, annotations)

    def _leaf(self, value: Any, ctx: _Context, seen: Optional[_Seen]) -> Any:
        result = self._transform(value)
        if result is not None:
            return self._finish(ctx, seen, result[0], [result[1]])
        return self._finish(ctx, seen, value, None)

    @staticmethod
    def _finish(ctx: _Context, seen: Optional[_Seen], value: Any, annotations: Any) -> Any:
        if seen is not None:
            seen.done = True
            seen.value = value
            seen.annotations = annotations
        ctx.annotations = annotations
        return value

    def _equality_annotations(self, identities: list[_Seen]) -> Any:
        result: dict[str, list[str]] = {}
        root: Optional[list[str]] = None
        for seen in identities:
            paths = [_to_path(seen)] + [_to_path(node) for node in seen.more or []]
            if len(paths) <= 1:
                continue
            if not self.dedupe:
                paths.sort(key=len)
            representative, *identical = paths
            if not representative:
                root = [stringify_path(p) for p in identical]
            else:
                result[stringify_path(representative)] = [stringify_path(p) for p in identical]
        ordered = {k: result[k] for k in js_key_order(list(result))}
        if root is not None:
            return [root] if not ordered else [root, ordered]
        return ordered or None

    # ------------------------------------------------------------------ deserializing

    def _untransform(self, value: Any, annotation: Any) -> Any:
        if isinstance(annotation, list):
            kind = annotation[0] if annotation else None
            name = annotation[1] if len(annotation) > 1 else None
            if kind == "symbol":
                symbol = self._symbols.by_id.get(name) if isinstance(name, str) else None
                if symbol is None:
                    raise ValueError("Trying to deserialize unknown symbol")
                return symbol
            if kind == "class":
                cls = self._classes.by_id.get(name) if isinstance(name, str) else None
                if cls is None:
                    raise ValueError(f"Trying to deserialize unknown class '{name}'")
                return _build_instance(cls, value)
            if kind == "custom":
                transformer = self._custom.get(name) if isinstance(name, str) else None
                if transformer is None:
                    raise ValueError("Trying to deserialize unknown custom value")
                return transformer.deserialize(value)
            if kind == "typed-array":
                return _typed_array_in(list(value), str(name))
            raise ValueError(f"Unknown transformation: {annotation}")
        if annotation == "undefined":
            return undefined
        if annotation == "bigint":
            return BigInt(int(value))
        if annotation == "Date":
            return _parse_date(value)
        if annotation == "Error":
            return self._plain_to_error(value)
        if annotation == "regexp":
            return JSRegExp.parse(str(value))
        if annotation == "set":
            return JSSet(value)
        if annotation == "map":
            return JSMap((pair[0], pair[1]) for pair in value)
        if annotation == "number":
            return _number(value)
        if annotation == "URL":
            return URL(value)
        raise ValueError(f"Unknown transformation: {annotation}")

    def _plain_to_error(self, value: dict[str, Any]) -> JSError:
        props = {p: value.get(p, undefined) for p in self.allowed_error_props if p != "stack"}
        message = value.get("message", undefined)
        error = JSError(
            "" if message is undefined else str(message),
            str(value.get("name", "Error")),
            stack=value.get("stack", undefined),
            props=props,
        )
        if "cause" in value:
            error.has_cause = True
            error.cause = value["cause"]
            if isinstance(error.cause, BaseException):
                error.__cause__ = error.cause
        return error

    def _apply_values(self, plain: Any, annotations: Any, legacy: bool) -> Any:
        def apply(node: Any, path: list[str], tree: Any, error: Optional[Exception]) -> Any:
            if tree is None:
                return node
            children = (tree[1] if len(tree) > 1 else None) if isinstance(tree, list) else tree
            if children:
                parent: Any = None
                rest: list[str] = []
                if error is None:
                    try:
                        parent, rest = walk_deep(node, path)
                    except Exception as exc:  # noqa: BLE001 - raised later, as superjson does
                        error = exc
                for child_key, child_tree in children.items():
                    apply(parent, rest + parse_path(child_key, legacy), child_tree, error)
            if not isinstance(tree, list):
                return node
            if error is not None:
                raise error
            return set_deep(node, path, lambda v: self._untransform(v, tree[0]))

        return apply(plain, [], annotations, None)


def _apply_equalities(plain: Any, annotations: Any, legacy: bool) -> Any:
    def apply(identical: list[str], path: str) -> None:
        nonlocal plain
        target = get_deep(plain, parse_path(path, legacy))
        for other in identical:
            plain = set_deep(plain, parse_path(other, legacy), lambda _v: target)

    if isinstance(annotations, list):
        root = annotations[0]
        for path in root:
            current = plain

            def same_root(_value: Any, root_value: Any = current) -> Any:
                return root_value

            plain = set_deep(plain, parse_path(path, legacy), same_root)
        if len(annotations) > 1 and annotations[1]:
            for key, identical in annotations[1].items():
                apply(identical, key)
    else:
        for key, identical in annotations.items():
            apply(identical, key)
    return plain


def _copy(value: Any) -> Any:
    t = type(value)
    if t is list:
        return [_copy(v) for v in value]
    if t is dict:
        return {k: _copy(v) for k, v in value.items() if k != "__proto__"}
    return value


def _object_fields(value: Any) -> dict[str, Any]:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: getattr(value, f.name) for f in dataclasses.fields(value)}
    if hasattr(value, "__dict__"):
        return dict(vars(value))
    slots: list[str] = []
    for cls in type(value).__mro__:
        names = getattr(cls, "__slots__", ())
        slots.extend([names] if isinstance(names, str) else names)
    return {name: getattr(value, name) for name in slots if hasattr(value, name)}


def _build_instance(cls: type, fields: Any) -> Any:
    instance: Any = object.__new__(cls)
    if isinstance(fields, dict):
        for name, value in fields.items():
            object.__setattr__(instance, name, value)
    return instance


_ = Undefined  # re-exported type, kept referenced for type checkers
