from __future__ import annotations

import array
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import pytest

import pysuperjson
from pysuperjson import (
    URL,
    BigInt,
    JSError,
    JSMap,
    JSRegExp,
    JSSet,
    SuperJSON,
    TypedArray,
    json_dumps,
    parse,
    serialize,
    stringify,
    undefined,
)
from pysuperjson._json import js_number

UTC = timezone.utc


def roundtrip(value, sj: SuperJSON | None = None):
    sj = sj or SuperJSON()
    return sj.parse(sj.stringify(value))


def test_plain_json_has_no_meta():
    assert serialize({"a": 1, "b": [True, None, "x"]}) == {"json": {"a": 1, "b": [True, None, "x"]}}
    assert stringify([1, 2.5, "é"]) == '{"json":[1,2.5,"é"]}'


def test_dates():
    moment = datetime(2026, 12, 20, 6, 30, 15, 123456, tzinfo=UTC)
    text = stringify({"at": moment})
    assert text == '{"json":{"at":"2026-12-20T06:30:15.123Z"},"meta":{"values":{"at":["Date"]},"v":1}}'
    back = parse(text)["at"]
    assert back == moment.replace(microsecond=123000)
    assert back.tzinfo is not None


def test_dates_other_zones_naive_and_date_objects():
    karachi = timezone(timedelta(hours=5))
    assert serialize(datetime(2026, 1, 1, 5, 0, tzinfo=karachi))["json"] == "2026-01-01T00:00:00.000Z"
    assert serialize(datetime(2026, 1, 1, 5, 0))["json"] == "2026-01-01T05:00:00.000Z"
    assert serialize(date(999, 2, 3))["json"] == "0999-02-03T00:00:00.000Z"


def test_unreadable_dates_become_none():
    for value in ["not a date", "+275760-09-13T00:00:00.000Z", None]:
        assert pysuperjson.deserialize({"json": value, "meta": {"values": ["Date"], "v": 1}}) is None
    loose = pysuperjson.deserialize({"json": "2026-01-02", "meta": {"values": ["Date"]}})
    assert loose == datetime(2026, 1, 2, tzinfo=UTC)


def test_special_numbers():
    text = stringify([math.nan, math.inf, -math.inf, -0.0, 0.0, 1e21, 1.0])
    assert text == (
        '{"json":["NaN","Infinity","-Infinity","-0",0,1e+21,1],'
        '"meta":{"values":{"0":["number"],"1":["number"],"2":["number"],"3":["number"]},"v":1}}'
    )
    back = parse(text)
    assert math.isnan(back[0]) and back[1] == math.inf and back[2] == -math.inf
    assert back[3] == 0 and math.copysign(1, back[3]) == -1


def test_bigints():
    big = 2**70
    text = stringify({"small": 5, "big": big, "forced": BigInt(5)})
    assert text == (
        '{"json":{"small":5,"big":"1180591620717411303424","forced":"5"},'
        '"meta":{"values":{"big":["bigint"],"forced":["bigint"]},"v":1}}'
    )
    back = parse(text)
    assert back == {"small": 5, "big": big, "forced": 5}
    assert type(back["big"]) is BigInt and type(back["small"]) is int


def test_unsafe_json_integers_read_as_numbers():
    # 2**60 written by JavaScript is a plain (imprecise) number, not a bigint.
    back = parse('{"json":1152921504606847000}')
    assert isinstance(back, float)
    assert stringify(back) == '{"json":1152921504606847000}'


def test_undefined():
    text = stringify({"a": undefined, "b": [undefined]})
    assert text == '{"json":{"a":null,"b":[null]},"meta":{"values":{"a":["undefined"],"b.0":["undefined"]},"v":1}}'
    back = parse(text)
    assert back["a"] is undefined and back["b"] == [undefined]
    assert repr(undefined) == "undefined" and not undefined


def test_sets_and_maps():
    value = {"tags": {"b", "a"}, "scores": JSMap([("x", 1), (2, "two")])}
    back = roundtrip(value)
    assert isinstance(back["tags"], JSSet) and back["tags"] == {"a", "b"}
    assert isinstance(back["scores"], JSMap) and back["scores"]["x"] == 1 and back["scores"][2] == "two"


def test_dict_with_non_string_keys_is_a_map():
    text = stringify({1: "one", (2, 3): "pair"})
    assert text == '{"json":[[1,"one"],[[2,3],"pair"]],"meta":{"values":["map"],"v":1}}'


def test_map_with_object_keys_keeps_identity():
    key = {"id": 1}
    other = {"id": 1}
    m = JSMap([(key, "first"), (other, "second")])
    assert len(m) == 2 and m[key] == "first" and m[other] == "second"
    back = roundtrip(m)
    keys = list(back)
    assert keys == [{"id": 1}, {"id": 1}] and back[keys[1]] == "second"


def test_js_set_semantics():
    s = JSSet([1, 1.0, "1", True, math.nan, math.nan, None, undefined, BigInt(1)])
    assert len(s) == 7
    assert math.nan in s and BigInt(1) in s and 1 in s
    s.discard("1")
    assert "1" not in s and len(s) == 6
    assert list(JSSet([3, 1, 2])) == [3, 1, 2]


def test_js_map_mutation_keeps_order():
    m = JSMap()
    m["b"] = 1
    m["a"] = 2
    m["b"] = 3
    del m["a"]
    m["c"] = 4
    assert list(m.items()) == [("b", 3), ("c", 4)]
    assert m == {"b": 3, "c": 4}


def test_referential_equality_is_restored():
    shared = {"z": 1}
    value = [shared, {"y": shared}, shared]
    text = stringify(value)
    assert text == '{"json":[{"z":1},{"y":{"z":1}},{"z":1}],"meta":{"referentialEqualities":{"0":["2","1.y"]},"v":1}}'
    back = parse(text)
    assert back[0] is back[2] is back[1]["y"]


def test_cycles():
    node: dict = {"name": "root"}
    node["self"] = node
    back = roundtrip(node)
    assert back["self"] is back
    items: list = []
    items.append(items)
    assert stringify(items) == '{"json":[null],"meta":{"referentialEqualities":[["0"]],"v":1}}'
    back_list = parse(stringify(items))
    assert back_list[0] is back_list


def test_dedupe():
    shared = {"z": 1}
    sj = SuperJSON(dedupe=True)
    text = sj.stringify([shared, shared])
    assert text == '{"json":[{"z":1},null],"meta":{"referentialEqualities":{"0":["1"]},"v":1}}'
    back = sj.parse(text)
    assert back[0] is back[1]


def test_key_order_and_escaping_match_javascript():
    text = stringify({"b": 1, "10": undefined, "2": 3, "x.y": undefined, "a\\b": undefined})
    assert text == (
        '{"json":{"2":3,"10":null,"b":1,"x.y":null,"a\\\\b":null},'
        '"meta":{"values":{"10":["undefined"],"x\\\\.y":["undefined"],"a\\\\\\\\b":["undefined"]},"v":1}}'
    )
    back = parse(text)
    assert back["x.y"] is undefined and back["a\\b"] is undefined and back["10"] is undefined


def test_regexps():
    text = stringify([JSRegExp("a/b", "gi"), re.compile("x/y", re.I | re.M)])
    assert text == '{"json":["/a/b/gi","/x\\\\/y/im"],"meta":{"values":{"0":["regexp"],"1":["regexp"]},"v":1}}'
    back = parse('{"json":"/a\\\\/b/gi","meta":{"values":["regexp"],"v":1}}')
    assert back == JSRegExp("a\\/b", "gi")
    assert back.to_pattern().search("A/B")
    assert JSRegExp.from_pattern(re.compile("")).source == "(?:)"


def test_urls():
    text = stringify(URL("https://example.com/a%20b"))
    assert text == '{"json":"https://example.com/a%20b","meta":{"values":["URL"],"v":1}}'
    assert isinstance(parse(text), URL)


def test_errors():
    try:
        try:
            raise KeyError("missing")
        except KeyError as inner:
            raise ValueError("bad value") from inner
    except ValueError as exc:
        text = stringify(exc)
    assert text == (
        '{"json":{"name":"ValueError","message":"bad value","cause":{"name":"KeyError","message":"\'missing\'"}},'
        '"meta":{"values":["Error",{"cause":["Error"]}],"v":1}}'
    )
    back = parse(text)
    assert isinstance(back, JSError) and back.name == "ValueError" and back.message == "bad value"
    assert isinstance(back.cause, JSError) and back.__cause__ is back.cause
    assert str(back) == "ValueError: bad value"
    assert JSError("no cause").has_cause is False


def test_error_props():
    sj = SuperJSON()
    sj.allow_error_props("code")

    class HttpError(Exception):
        def __init__(self, message: str, code: int) -> None:
            super().__init__(message)
            self.code = code

    text = sj.stringify(HttpError("nope", 404))
    assert text == '{"json":{"name":"HttpError","message":"nope","code":404},"meta":{"values":["Error"],"v":1}}'
    back = sj.parse(text)
    assert back.props == {"code": 404}
    assert sj.stringify(back) == text


def test_typed_arrays_and_bytes():
    text = stringify([b"\x00\xff", TypedArray("Float32Array", [0.5, math.nan]), array.array("h", [1, -2])])
    assert text == (
        '{"json":[[0,255],[0.5,"NaN"],[1,-2]],"meta":{"values":{"0":[["typed-array","Uint8Array"]],'
        '"1":[["typed-array","Float32Array"]],"2":[["typed-array","Int16Array"]]},"v":1}}'
    )
    back = parse(text)
    assert back[0] == b"\x00\xff"
    assert back[1].kind == "Float32Array" and math.isnan(back[1][1])
    assert back[2] == TypedArray("Int16Array", [1, -2])
    big = parse(stringify(TypedArray("BigInt64Array", [-(2**63)])))
    assert big == TypedArray("BigInt64Array", [-(2**63)]) and type(big[0]) is BigInt


@dataclass
class Point:
    x: int
    y: int


class Account:
    def __init__(self, owner: str, secret: str) -> None:
        self.owner = owner
        self.secret = secret


def test_registered_classes():
    sj = SuperJSON()
    sj.register_class(Point)
    sj.register_class(Account, "acct", allow_props=["owner"])
    text = sj.stringify([Point(1, 2), Account("me", "hunter2")])
    assert text == (
        '{"json":[{"x":1,"y":2},{"owner":"me"}],'
        '"meta":{"values":{"0":[["class","Point"]],"1":[["class","acct"]]},"v":1}}'
    )
    back = sj.parse(text)
    assert back[0] == Point(1, 2)
    assert isinstance(back[1], Account) and back[1].owner == "me" and not hasattr(back[1], "secret")
    with pytest.raises(ValueError, match="unknown class"):
        SuperJSON().parse(text)


def test_unregistered_dataclass_is_a_plain_object():
    assert serialize(Point(3, 4)) == {"json": {"x": 3, "y": 4}}


def test_custom_transformers():
    from decimal import Decimal

    sj = SuperJSON()
    sj.register_custom("decimal.js", lambda v: isinstance(v, Decimal), str, Decimal)
    text = sj.stringify({"price": Decimal("10.50")})
    assert text == '{"json":{"price":"10.50"},"meta":{"values":{"price":[["custom","decimal.js"]]},"v":1}}'
    assert sj.parse(text) == {"price": Decimal("10.50")}


def test_symbols():
    class Sentinel:
        description = "marker"

    marker = Sentinel()
    sj = SuperJSON()
    sj.register_symbol(marker, "my-marker")
    text = sj.stringify({"m": marker})
    assert text == '{"json":{"m":"marker"},"meta":{"values":{"m":[["symbol","my-marker"]]},"v":1}}'
    assert sj.parse(text)["m"] is marker
    with pytest.raises(ValueError, match="unknown symbol"):
        SuperJSON().parse(text)


def test_prototype_pollution_keys_are_refused():
    with pytest.raises(ValueError, match="prototype pollution"):
        stringify({"__proto__": 1})
    with pytest.raises(ValueError, match="not allowed"):
        pysuperjson.deserialize({"json": {}, "meta": {"values": {"__proto__.x": ["undefined"]}, "v": 1}})


def test_unknown_annotation_is_an_error():
    with pytest.raises(ValueError, match="Unknown transformation"):
        pysuperjson.deserialize({"json": 1, "meta": {"values": ["nope"], "v": 1}})


def test_legacy_paths_without_version():
    payload = {"json": {"a.b": None}, "meta": {"values": {"a\\.b": ["undefined"]}}}
    assert pysuperjson.deserialize(payload) == {"a.b": undefined}


def test_deserialize_does_not_touch_input_unless_in_place():
    payload = {"json": {"d": "1970-01-01T00:00:00.000Z"}, "meta": {"values": {"d": ["Date"]}, "v": 1}}
    out = pysuperjson.deserialize(payload)
    assert isinstance(out["d"], datetime) and payload["json"]["d"] == "1970-01-01T00:00:00.000Z"
    out2 = pysuperjson.deserialize(payload, in_place=True)
    assert out2 is payload["json"]


def test_tuples_and_frozensets():
    assert serialize((1, 2)) == {"json": [1, 2]}
    assert serialize(frozenset([1]))["meta"]["values"] == ["set"]


def test_unknown_types_fail_when_stringified():
    with pytest.raises(TypeError, match="not JSON serializable"):
        stringify({"x": object()})


def test_js_number_format():
    cases = {1.0: "1", 0.1: "0.1", 1e21: "1e+21", 1e20: "100000000000000000000", 1e-7: "1e-7", 1e-6: "0.000001"}
    for value, expected in cases.items():
        assert js_number(value) == expected


def test_json_dumps_escapes_like_javascript():
    assert json_dumps(["\ud800", "\u2028", "\x00", "é"]) == '["\\ud800","\u2028","\\u0000","é"]'


def test_default_instance_helpers():
    pysuperjson.register_class(Point, "PointForDefault")
    try:
        assert stringify(Point(1, 1)).endswith('"meta":{"values":[["class","PointForDefault"]],"v":1}}')
    finally:
        pysuperjson.default = pysuperjson.SuperJSON()
