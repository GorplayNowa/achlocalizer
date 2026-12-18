"""Helpers for building synthetic (anonymized) Steam achievement schemas.

Used by tests and by ``scripts/make_examples.py``; never touches real Steam
files.
"""

from __future__ import annotations

import struct
from typing import Any

from achlocalizer.core.kv import (
    KVEntry,
    KVFile,
    KVObject,
    KVType,
    KVValue,
    serialize_kv_binary,
)


def kv_value(value: Any) -> KVValue:
    """Convert a Python value / typed tuple into a KVValue."""
    if isinstance(value, KVValue):
        return value
    if isinstance(value, dict):
        obj = KVObject()
        for k, v in value.items():
            obj.append(k, kv_value(v))
        return KVValue.begin(obj)
    if isinstance(value, tuple):
        kind = value[0]
        payload = value[1] if len(value) > 1 else None
        if kind == "INT32":
            return KVValue.int32(int(payload))
        if kind == "UINT64":
            return KVValue.uint64(int(payload))
        if kind == "FLOAT32":
            return KVValue(KVType.FLOAT32, raw=struct.pack("<f", float(payload)))
        if kind == "POINTER":
            return KVValue(KVType.POINTER, raw=int(payload).to_bytes(4, "little", signed=False))
        if kind == "COLOR":
            return KVValue(KVType.COLOR, raw=int(payload).to_bytes(4, "little", signed=False))
        if kind == "STRING":
            raw = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
            return KVValue.string_raw(raw)
        if kind == "WIDESTRING":
            return KVValue.widestring(str(payload))
        if kind == "END":
            raise ValueError("END не является значением")
        raise ValueError(f"Неизвестный тип значения: {kind}")
    if isinstance(value, bool):  # bool is subclass of int: keep explicit
        return KVValue.int32(int(value))
    if isinstance(value, int):
        return KVValue.int32(value)
    if isinstance(value, float):
        return KVValue(KVType.FLOAT32, raw=struct.pack("<f", value))
    if isinstance(value, bytes):
        return KVValue.string_raw(value)
    return KVValue.from_text(str(value))


def text_map(mapping: dict[str, Any]) -> KVObject:
    obj = KVObject()
    for lang, value in mapping.items():
        obj.append(lang, kv_value(value))
    return obj


def achievement_obj(ach: dict[str, Any]) -> KVObject:
    obj = KVObject()
    obj.append("name", KVValue.from_text(ach["name"]))
    display = KVObject()
    legacy = bool(ach.get("legacy"))
    title = ach.get("title")
    if title is not None:
        if legacy:
            text = title if isinstance(title, str) else title.get(ach.get("_legacy_lang", "english"), "")
            display.append("name", KVValue.from_text(text))
        else:
            display.append("name", KVValue.begin(text_map(title)))
    desc = ach.get("desc")
    if desc is not None:
        if legacy:
            text = desc if isinstance(desc, str) else desc.get(ach.get("_legacy_lang", "english"), "")
            display.append("desc", KVValue.from_text(text))
        else:
            display.append("desc", KVValue.begin(text_map(desc)))
    if "hidden" in ach:
        display.append("hidden", KVValue.int32(ach["hidden"]))
    if "icon" in ach:
        display.append("icon", KVValue.from_text(ach["icon"]))
    if "icon_gray" in ach:
        display.append("icon_gray", KVValue.from_text(ach["icon_gray"]))
    for k, v in (ach.get("display_extra") or {}).items():
        display.append(k, kv_value(v))
    obj.append("display", KVValue.begin(display))
    for k, v in (ach.get("extra") or {}).items():
        obj.append(k, kv_value(v))
    return obj


def build_schema(
    *,
    app_id: str = "999001",
    gamename: str = "Synthetic Test Game",
    version: Any = 1700000000,
    version_as_int: bool = True,
    achievements: list[dict[str, Any]] | None = None,
    groups: list[dict[str, Any]] | None = None,
    extra_stats: list[dict[str, Any]] | None = None,
    root_extra: dict[str, Any] | None = None,
    trailer: bytes = b"\x08",
) -> bytes:
    """Build a valid Steam-like ``UserGameStatsSchema`` binary from dicts."""
    root = KVObject()
    root.append("gamename", KVValue.from_text(gamename))
    if version is not None:
        if version_as_int:
            root.append("version", KVValue.int32(int(version)))
        else:
            root.append("version", KVValue.from_text(str(version)))

    stats = KVObject()
    stat_objects: dict[str, KVObject] = {}

    def ensure_stat(stat_id: str, type_value: str) -> KVObject:
        if stat_id not in stat_objects:
            stat_obj = KVObject()
            stat_obj.append("type", KVValue.from_text(type_value))
            stat_obj.append("bits", KVValue.begin(KVObject()))
            stats.append(stat_id, KVValue.begin(stat_obj))
            stat_objects[stat_id] = stat_obj
        return stat_objects[stat_id]

    bit_counters: dict[str, int] = {}
    for ach in achievements or []:
        stat_id = str(ach.get("stat", "0"))
        type_value = str(ach.get("type", "ACHIEVEMENTS"))
        stat_obj = ensure_stat(stat_id, type_value)
        bits = stat_obj.get_object("bits")
        assert bits is not None
        bit_id = str(ach.get("bit", bit_counters.get(stat_id, 0)))
        bit_counters[stat_id] = bit_counters.get(stat_id, 0) + 1
        bits.append(bit_id, KVValue.begin(achievement_obj(ach)))

    for extra in extra_stats or []:
        stat_obj = KVObject()
        stat_obj.append("type", KVValue.from_text(str(extra.get("type", "INT"))))
        for k, v in (extra.get("fields") or {}).items():
            stat_obj.append(k, kv_value(v))
        stats.append(str(extra["id"]), KVValue.begin(stat_obj))

    root.append("stats", KVValue.begin(stats))
    if groups:
        groups_obj = KVObject()
        for group in groups:
            g = KVObject()
            name = group.get("name", {})
            if isinstance(name, str):
                g.append("name", KVValue.from_text(name))
            else:
                g.append("name", KVValue.begin(text_map(name)))
            if "order" in group:
                g.append("order", KVValue.int32(int(group["order"])))
            for k, v in (group.get("extra") or {}).items():
                g.append(k, kv_value(v))
            groups_obj.append(str(group["id"]), KVValue.begin(g))
        root.append("groups", KVValue.begin(groups_obj))
    for k, v in (root_extra or {}).items():
        root.append(k, kv_value(v))
    # KVFile serialization appends the root-object END itself; the trailer here
    # is the trailing list terminator that Steam writes after it (one extra 0x08).
    doc = KVFile(root_key=str(app_id).encode("utf-8"), root=root, trailer=trailer)
    return serialize_kv_binary(doc)


def demo_achievements() -> list[dict[str, Any]]:
    """A rich, anonymized achievement set covering edge cases."""
    long_en = (
        "Reach the highest tower of the Clockwork Citadel without losing a single gear, "
        "then return to the Archivist and tell him the whole story from the beginning to the end."
    )
    long_ru = (
        "Доберитесь до самой высокой башни Часовой цитадели, не потеряв ни одной шестерёнки, "
        "а затем вернитесь к Архивариусу и расскажите ему всю историю с начала и до конца — "
        "подробно, с ёлками, «кавычками», тире — и ничего не забудьте."
    )
    return [
        {
            "name": "ACH_FIRST_STEP",
            "title": {
                "english": "First Step",
                "german": "Der erste Schritt",
                "french": "Premier pas",
                "schinese": "第一步",
            },
            "desc": {
                "english": "Complete the tutorial chapter.",
                "german": "Schließe das Tutorial-Kapitel ab.",
                "french": "Terminez le chapitre tutoriel.",
            },
            "hidden": 0,
            "icon": "first_step.jpg",
            "icon_gray": "first_step_bw.jpg",
            "extra": {"psn_trophy": 1, "groupid": 1},
        },
        {
            "name": "ACH_ALCHEMIST",
            "title": {"english": "Alchemist’s “Morning” — Ёж & Co.", "russian": "«Утро» алхимика — Ёж и Ко"},
            "desc": {
                "english": "Brew 10 potions before breakfast: mix «ёж» and — dash — carefully.",
                "russian": "Сварите 10 зелий до завтрака: аккуратно смешайте «ёж» и — тире — по рецепту.",
            },
            "hidden": 1,
            "icon": "alchemist.jpg",
            "icon_gray": "alchemist_bw.jpg",
        },
        {
            "name": "ACH_EMPTY_DESC",
            "title": {"english": "Silent Watcher"},
            "desc": {"english": ""},
            "hidden": 0,
            "icon": "watcher.jpg",
            "groupid": 2,
        },
        {
            "name": "ACH_LONG_TEXT",
            "title": {"english": "The Whole Story", "russian": "Вся история целиком"},
            "desc": {"english": long_en, "russian": long_ru},
            "hidden": 0,
            "icon": "story.jpg",
        },
        {
            "name": "ACH_NO_RUSSIAN_YET",
            "title": {"english": "Beyond the Clockwork Gate"},
            "desc": {"english": "Enter the gate that only opens at midnight."},
            "hidden": 2,
            "icon": "gate.jpg",
            "icon_gray": "gate_bw.jpg",
            "extra": {"progress": 1},
        },
        {
            "name": "ACH_LEGACY_NOTES",
            "title": {
                "english": "Old Ledger",
                "german": "Altes Hauptbuch",
                "italian": b"Besch\xfctzerinstinkt",  # legacy cp1252 bytes, preserved as-is
            },
            "desc": {
                "english": "Read the old ledger.",
                "german": "Lies das alte Hauptbuch.",
                "spanish": ("WIDESTRING", "Título ancho — тест"),
            },
            "hidden": 0,
            "extra": {"bsetbytrustedgs": 1},
        },
        {
            "name": "ACH_JUNK_VALUE",
            "title": {"english": "Junk Slot", "russian": 1337},  # non-string junk instead of text
            "desc": {"english": "Find the junk value."},
            "hidden": 0,
        },
    ]


def demo_groups() -> list[dict[str, Any]]:
    return [
        {"id": "1", "name": {"english": "Basics", "russian": "Основы"}, "order": 1},
        {"id": "2", "name": {"english": "Secrets", "german": "Geheimnisse"}, "order": 0},
    ]


def demo_extra_stats() -> list[dict[str, Any]]:
    return [
        {
            "id": "5000",
            "type": "INT",
            "fields": {
                "name": ("STRING", "Player.accum.iScore"),
                "default": ("INT32", 0),
                "min": ("INT32", 0),
                "max": ("INT32", 1000),
            },
        },
        {
            "id": "5001",
            "type": "FLOAT",
            "fields": {"name": "Player.accum.fSpeed", "default": ("FLOAT32", 1.5)},
        },
    ]


def build_demo_schema(**overrides: Any) -> bytes:
    params: dict[str, Any] = {
        "app_id": "999001",
        "gamename": "Clockwork Citadel (synthetic)",
        "version": 1700000000,
        "version_as_int": True,
        "achievements": demo_achievements(),
        "groups": demo_groups(),
        "extra_stats": demo_extra_stats(),
        "root_extra": {
            "unknown_root_blob": ("STRING", "keep-me-verbatim"),
            "unknown_root_int": ("INT32", 4242),
            "unknown_root_uint64": ("UINT64", 0x1122334455667788),
            "unknown_root_color": ("COLOR", 0xFF336699),
            "unknown_root_float": ("FLOAT32", 2.5),
        },
    }
    params.update(overrides)
    return build_schema(**params)

