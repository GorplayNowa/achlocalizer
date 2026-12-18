"""Tests for the lossless binary KeyValues parser/serializer."""

from __future__ import annotations

import struct

import pytest

from helpers import build_schema
from achlocalizer.core.kv import (
    KVError,
    KVFile,
    KVObject,
    KVParseError,
    KVStringCodec,
    KVType,
    KVValue,
    diff_kv,
    parse_kv_binary,
    serialize_kv_binary,
)


def test_all_scalar_types_roundtrip_byte_identically():
    data = build_schema(
        app_id="123",
        gamename="All Types",
        achievements=[
            {
                "name": "ACH_ONE",
                "title": {"english": "Hello", "spanish": ("WIDESTRING", "Hola — широко")},
                "desc": {"english": "Desc"},
                "hidden": 0,
                "display_extra": {
                    "f32": ("FLOAT32", 3.25),
                    "ptr": ("POINTER", 0xDEADBEEF),
                    "col": ("COLOR", 0xFF112233),
                    "u64": ("UINT64", 0x0102030405060708),
                    "raw_bad_utf8": ("STRING", b"Besch\xfctzer"),
                },
                "extra": {"token_int": ("INT32", -7)},
            }
        ],
    )
    doc = parse_kv_binary(data)
    assert serialize_kv_binary(doc) == data
    types = set()

    def walk(obj: KVObject):
        for entry in obj.entries:
            types.add(entry.value.type)
            if entry.value.obj is not None:
                walk(entry.value.obj)

    walk(doc.root)
    assert KVType.STRING in types
    assert KVType.INT32 in types
    assert KVType.FLOAT32 in types
    assert KVType.POINTER in types
    assert KVType.COLOR in types
    assert KVType.UINT64 in types
    assert KVType.WIDESTRING in types
    assert KVType.END not in types


def test_widestring_encoding_and_text_roundtrip():
    node = KVValue.widestring("Привет — wide")
    assert node.type == KVType.WIDESTRING
    assert node.text == "Привет — wide"
    obj = KVObject()
    obj.append("w", node)
    root = KVObject()
    root.append("inner", KVValue.begin(obj))
    data = serialize_kv_binary(KVFile(root_key=b"1", root=root, trailer=b"\x08"))
    assert b"\x05w\x00" in data
    doc = parse_kv_binary(data)
    assert serialize_kv_binary(doc) == data
    assert doc.root.get_object("inner").get("w").text == "Привет — wide"


def test_order_duplicates_and_unknown_fields_are_preserved():
    root = KVObject()
    root.append("b", KVValue.from_text("second"))
    root.append("a", KVValue.from_text("first"))
    root.append("a", KVValue.from_text("duplicate"))
    root.append("mystery", KVValue(KVType.UINT64, raw=(42).to_bytes(8, "little")))
    data = serialize_kv_binary(KVFile(root_key=b"77", root=root, trailer=b"\x08"))
    doc = parse_kv_binary(data)
    assert [e.key_text for e in doc.root.entries] == ["b", "a", "a", "mystery"]
    assert doc.root.find("a").value.text == "first"
    assert [e.value.text for e in doc.root.find_all("a")] == ["first", "duplicate"]
    assert serialize_kv_binary(doc) == data


def test_strings_of_any_length_and_unicode():
    long_text = "Ёж — «кавычки» — " * 300 + "конец"
    assert len(long_text.encode("utf-8")) > 5000
    data = build_schema(achievements=[{"name": "ACH_X", "title": {"english": long_text}, "desc": {"english": "x" * 1000}}])
    doc = parse_kv_binary(data)
    stats = doc.root.get_object("stats").get_object("0").get_object("bits").get_object("0")
    display = stats.get_object("display")
    assert display.get_object("name").get_string("english") == long_text
    assert display.get_object("desc").get_string("english") == "x" * 1000
    assert serialize_kv_binary(doc) == data


def test_non_utf8_bytes_are_decoded_with_fallback_and_kept_raw():
    data = build_schema(achievements=[{"name": "A", "title": {"italian": b"Besch\xfctzerinstinkt"}, "desc": {"english": "d"}}])
    doc = parse_kv_binary(data)
    bits = doc.root.get_object("stats").get_object("0").get_object("bits").get_object("0")
    value = bits.get_object("display").get_object("name").get("italian")
    assert value.raw == b"Besch\xfctzerinstinkt"
    assert value.encoding == "cp1252"
    assert value.text == "Beschützerinstinkt"
    # untouched string keeps its original bytes
    assert serialize_kv_binary(doc) == data
    # setting the same text must not rewrite the raw bytes
    assert value.set_text_keep_raw_if_equal("Beschützerinstinkt") is False
    assert value.raw == b"Besch\xfctzerinstinkt"
    # setting a different text writes valid UTF-8
    assert value.set_text_keep_raw_if_equal("Beschützer — новый") is True
    assert value.raw == "Beschützer — новый".encode("utf-8")


def test_codec_decode_and_encode_errors():
    text, enc = KVStringCodec.decode("Привет".encode("utf-8"))
    assert (text, enc) == ("Привет", "utf-8")
    text, enc = KVStringCodec.decode(b"\xff\xfe bad")
    assert enc == "cp1252" or enc == "latin-1"
    with pytest.raises(KVError):
        KVStringCodec.encode("bad\x00text")


def test_parse_errors_are_reported_with_offsets():
    with pytest.raises(KVParseError):
        parse_kv_binary(b"")
    with pytest.raises(KVParseError):
        parse_kv_binary(b"\x01abc\x00")  # does not start with BEGIN
    with pytest.raises(KVParseError):
        parse_kv_binary(b"\x00root\x00\x01key\x00value")  # unterminated string value
    with pytest.raises(KVParseError):
        parse_kv_binary(b"\x00root\x00\x00sub\x00")  # missing ENDs
    with pytest.raises(KVParseError):
        parse_kv_binary(b"\x00root\x00\x02num\x00\x01\x02")  # truncated int32
    with pytest.raises(KVParseError):
        parse_kv_binary(b"\x00root\x00\x09weird\x00")  # unknown tag
    data = build_schema(achievements=[{"name": "A", "title": {"english": "x"}, "desc": {"english": "y"}}])
    with pytest.raises(KVParseError):
        parse_kv_binary(data + b"GARBAGE")


def test_trailer_is_optional_on_parse_and_preserved():
    root = KVObject()
    root.append("k", KVValue.from_text("v"))
    with_one = serialize_kv_binary(KVFile(root_key=b"5", root=root, trailer=b"\x08"))
    without = serialize_kv_binary(KVFile(root_key=b"5", root=root, trailer=b""))
    assert parse_kv_binary(with_one).trailer == b"\x08"
    assert parse_kv_binary(without).trailer == b""
    assert serialize_kv_binary(parse_kv_binary(without)) == without


def test_text_setter_rejects_nul_and_non_strings():
    value = KVValue.from_text("ok")
    with pytest.raises(KVError):
        value.text = "bad\x00"
    number = KVValue.int32(5)
    with pytest.raises(KVError):
        number.text = "x"
    assert number.int_value == 5
    with pytest.raises(KVError):
        KVValue.from_bytes_fixed(KVType.UINT64, b"\x00" * 4)


def test_object_helpers_and_serialize_validation():
    obj = KVObject()
    obj.append("a", KVValue.int32(1))
    obj.set_string("b", "bee")
    assert obj.get_string("b") == "bee"
    assert obj.set_string("b", "bee") is False
    obj.set_string("c", "sea")
    assert "c" in obj and len(obj) == 3
    assert obj.remove("a") == 1
    assert obj.find("a") is None
    bad = KVObject()
    bad.append("x", KVValue(KVType.INT32, raw=b"\x01\x02"))
    with pytest.raises(KVError):
        serialize_kv_binary(KVFile(root_key=b"1", root=bad, trailer=b""))
    bad_entry = KVObject()
    with pytest.raises(KVError):
        bad_entry.append("x\x00y", KVValue.from_text("v"))
    # bytes key with NUL bypasses the string helper and is rejected on serialize
    from achlocalizer.core.kv import KVEntry

    bad_entry.entries.append(KVEntry(b"x\x00y", KVValue.from_text("v")))
    with pytest.raises(KVError):
        serialize_kv_binary(KVFile(root_key=b"1", root=bad_entry, trailer=b""))


def test_diff_kv_reports_value_and_structure_changes():
    a = parse_kv_binary(build_schema(achievements=[{"name": "A", "title": {"english": "old"}, "desc": {"english": "d"}}]))
    b = parse_kv_binary(build_schema(achievements=[{"name": "A", "title": {"english": "new", "russian": "нов"}, "desc": {"english": "d"}}]))
    diffs = diff_kv(a, b)
    paths = sorted("/".join(d.path) for d in diffs)
    assert paths == [
        "stats/0/bits/0/display/name/english",
        "stats/0/bits/0/display/name/russian",
    ]
    kinds = {d.kind for d in diffs}
    assert kinds == {"value", "added"}

