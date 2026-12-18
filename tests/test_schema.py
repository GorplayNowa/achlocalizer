"""Tests for the Steam schema model and verified translation builder."""

from __future__ import annotations

import pytest

from helpers import build_demo_schema, build_schema, demo_achievements
from achlocalizer.core.kv import KVObject, KVType, KVValue, parse_kv_binary, serialize_kv_binary
from achlocalizer.core.schema import (
    LegacyDisplayError,
    SteamSchema,
    _verify,
    apply_translations,
    diff_schemas,
    validate_bytes,
)


def _schema(data: bytes) -> SteamSchema:
    return SteamSchema(parse_kv_binary(data))


def test_extract_summary_and_items(demo_bytes):
    schema = _schema(demo_bytes)
    assert schema.app_id == "999001"
    assert schema.gamename == "Clockwork Citadel (synthetic)"
    assert schema.version == 1700000000
    assert len(schema.achievements) == 7
    assert len(schema.groups) == 2
    assert len(schema.items) == 9
    keys = [a.key for a in schema.achievements]
    assert keys == [
        "ACH_FIRST_STEP",
        "ACH_ALCHEMIST",
        "ACH_EMPTY_DESC",
        "ACH_LONG_TEXT",
        "ACH_NO_RUSSIAN_YET",
        "ACH_LEGACY_NOTES",
        "ACH_JUNK_VALUE",
    ]
    first = schema.achievements[0]
    assert first.title.kind == "map"
    assert first.title.source_text("english") == "First Step"
    assert first.title.existing_text("russian") is None
    assert first.desc.source_text("english") == "Complete the tutorial chapter."
    assert first.hidden == 0
    assert first.icon == "first_step.jpg"
    alch = schema.find_item("ACH_ALCHEMIST")
    assert alch.hidden == 1
    assert alch.title.existing_text("russian") == "«Утро» алхимика — Ёж и Ко"
    assert "ё" in alch.desc.existing_text("russian")
    long_item = schema.find_item("ACH_LONG_TEXT")
    assert len(long_item.desc.existing_text("russian").encode("utf-8")) > 300
    # group items
    group_keys = [g.key for g in schema.groups]
    assert group_keys == ["__group__/1", "__group__/2"]
    assert schema.find_item("__group__/1").title.existing_text("russian") == "Основы"
    # junk INT32 value is not returned as text
    junk = schema.find_item("ACH_JUNK_VALUE")
    assert junk.title.has_language("russian")
    assert junk.title.existing_text("russian") is None
    # WIDESTRING language value is readable
    notes = schema.find_item("ACH_LEGACY_NOTES")
    assert notes.desc.existing_text("spanish") == "Título ancho — тест"


def test_languages_and_non_utf8_detection(demo_bytes):
    schema = _schema(demo_bytes)
    langs = schema.languages()
    assert {"english", "german", "french", "schinese", "russian", "italian", "spanish"} <= set(langs)
    assert "token" not in langs
    non_utf8 = schema.non_utf8_strings()
    assert len(non_utf8) == 1
    assert non_utf8[0]["encoding"] == "cp1252"
    assert non_utf8[0]["text"] == "Beschützerinstinkt"
    assert non_utf8[0]["path"].endswith("display/name/italian")
    summary = schema.summary()
    assert summary["achievements"] == 7
    assert summary["groups"] == 2
    assert summary["non_utf8_strings"] == 1
    assert summary["legacy_display_achievements"] == 0


def test_token_metadata_is_not_a_language():
    data = build_schema(
        achievements=[
            {
                "name": "ACH_TOKEN",
                "title": {"english": "Tokenised", "token": ("INT32", 4242), "russian": "Токен"},
                "desc": {"english": "d"},
            }
        ]
    )
    schema = _schema(data)
    item = schema.achievements[0]
    assert "token" not in item.title.languages()
    assert item.title.source_text("english") == "Tokenised"
    assert item.title.existing_text("russian") == "Токен"
    assert "token" not in schema.languages()


def test_legacy_display_detection(legacy_schema_path):
    with open(legacy_schema_path, "rb") as fh:
        data = fh.read()
    schema = _schema(data)
    assert len(schema.achievements) == 2
    legacy = schema.find_item("ACH_LEGACY_ONE")
    modern = schema.find_item("ACH_MODERN_ONE")
    assert legacy.title.kind == "legacy_string"
    assert legacy.desc.kind == "legacy_string"
    assert legacy.title.source_text("english") == "Old Title"
    assert modern.title.kind == "map"
    assert schema.warnings and "legacy" in schema.warnings[0].lower()
    assert schema.summary()["legacy_display_achievements"] == 1


def test_legacy_slot_requires_opt_in_and_converts(legacy_schema_path):
    with open(legacy_schema_path, "rb") as fh:
        data = fh.read()
    schema = _schema(data)
    legacy = schema.find_item("ACH_LEGACY_ONE")
    with pytest.raises(LegacyDisplayError):
        legacy.title.set_text("russian", "Старый заголовок")
    # opt-in conversion keeps the old English text and adds Russian
    action = legacy.title.set_text("russian", "Старый заголовок", allow_legacy_conversion=True)
    assert action == "converted"
    assert legacy.title.kind == "map"
    assert legacy.title.existing_text("english") == "Old Title"
    assert legacy.title.existing_text("russian") == "Старый заголовок"


def test_apply_translations_adds_russian_and_verifies(demo_bytes):
    translations = {
        "ACH_FIRST_STEP": {"title": "Первый шаг", "description": "Пройдите обучающую главу."},
        "ACH_NO_RUSSIAN_YET": {"title": "За механическими вратами", "description": "Войдите в врата, открывающиеся в полночь."},
        "ACH_EMPTY_DESC": {"title": "Молчаливый наблюдатель", "description": "Описание появилось."},
        "ACH_ALCHEMIST": {"title": "", "description": ""},  # empty: keep existing Russian
    }
    result = apply_translations(demo_bytes, translations, target_language="russian", source_language="english")
    assert result.ok, result.errors
    assert result.errors == []
    assert result.data is not None
    assert result.app_id == "999001"
    assert result.identical_to_original is False
    actions = {(c.key, c.field): c.action for c in result.changes}
    assert actions[("ACH_FIRST_STEP", "title")] == "added"
    assert actions[("ACH_FIRST_STEP", "description")] == "added"
    assert actions[("ACH_NO_RUSSIAN_YET", "title")] == "added"
    assert actions[("ACH_EMPTY_DESC", "description")] == "added"
    assert actions[("ACH_ALCHEMIST", "title")] == "unchanged"
    assert actions[("ACH_ALCHEMIST", "description")] == "unchanged"
    assert result.verification.ok
    assert result.verification.verified_changes == 6
    assert result.verification.expected_changes == 6

    # re-read the built bytes independently
    built = parse_kv_binary(result.data)
    rebuilt_schema = SteamSchema(built)
    assert rebuilt_schema.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг"
    assert rebuilt_schema.find_item("ACH_FIRST_STEP").desc.existing_text("russian") == "Пройдите обучающую главу."
    assert rebuilt_schema.find_item("ACH_EMPTY_DESC").desc.existing_text("russian") == "Описание появилось."
    # existing Russian was not overwritten by empty strings
    assert rebuilt_schema.find_item("ACH_ALCHEMIST").title.existing_text("russian") == "«Утро» алхимика — Ёж и Ко"
    # original data in the other languages is intact
    assert rebuilt_schema.find_item("ACH_FIRST_STEP").title.existing_text("english") == "First Step"
    assert rebuilt_schema.find_item("ACH_FIRST_STEP").title.existing_text("german") == "Der erste Schritt"
    assert rebuilt_schema.gamename == "Clockwork Citadel (synthetic)"
    # unknown root fields and opaque stats survived
    assert built.root.get("unknown_root_blob").text == "keep-me-verbatim"
    assert built.root.get("unknown_root_uint64").type == KVType.UINT64
    assert built.root.get("unknown_root_color").raw == (0xFF336699).to_bytes(4, "little")
    stats = built.root.get_object("stats")
    assert stats.get_object("5000").get_string("name") == "Player.accum.iScore"
    assert stats.get_object("5001").get("default").type == KVType.FLOAT32
    # built document is lossless too
    assert serialize_kv_binary(built) == result.data


def test_apply_translations_replaces_existing_and_junk_values(demo_bytes):
    translations = {
        "ACH_ALCHEMIST": {"title": "Новое название алхимика", "description": "Новое описание."},
        "ACH_JUNK_VALUE": {"title": "Слот с мусором", "description": "Найдите мусорное значение."},
        "ACH_LEGACY_NOTES": {"title": "Старый журнал", "description": ""},
    }
    result = apply_translations(demo_bytes, translations)
    assert result.ok, result.errors
    actions = {(c.key, c.field): c.action for c in result.changes}
    assert actions[("ACH_ALCHEMIST", "title")] == "updated"
    assert actions[("ACH_ALCHEMIST", "description")] == "updated"
    assert actions[("ACH_JUNK_VALUE", "title")] == "replaced"  # INT32 junk replaced by STRING
    assert actions[("ACH_LEGACY_NOTES", "title")] == "added"
    rebuilt = SteamSchema(parse_kv_binary(result.data))
    assert rebuilt.find_item("ACH_ALCHEMIST").title.existing_text("russian") == "Новое название алхимика"
    assert rebuilt.find_item("ACH_JUNK_VALUE").title.existing_text("russian") == "Слот с мусором"
    assert rebuilt.find_item("ACH_JUNK_VALUE").title.existing_text("english") == "Junk Slot"
    # translated into German (an existing language) as well
    result_de = apply_translations(
        demo_bytes,
        {"ACH_FIRST_STEP": {"title": "Erster Schritt", "description": "Schließe das Kapitel ab."}},
        target_language="german",
    )
    assert result_de.ok
    rebuilt_de = SteamSchema(parse_kv_binary(result_de.data))
    assert rebuilt_de.find_item("ACH_FIRST_STEP").title.existing_text("german") == "Erster Schritt"


def test_no_changes_means_byte_identical(demo_bytes):
    for translations in ({}, {"ACH_FIRST_STEP": {"title": "", "description": ""}}, {"UNKNOWN_KEY": {"title": "X"}}):
        result = apply_translations(demo_bytes, translations)
        assert result.ok, result.errors
        assert result.identical_to_original is True
        assert result.data == demo_bytes
        assert result.verification.expected_changes == 0
    unknown = apply_translations(demo_bytes, {"UNKNOWN_KEY": {"title": "X"}})
    assert unknown.unknown_keys == ["UNKNOWN_KEY"]


def test_legacy_skipped_and_converted_via_flag(legacy_schema_path):
    with open(legacy_schema_path, "rb") as fh:
        data = fh.read()
    translations = {
        "ACH_LEGACY_ONE": {"title": "Старый заголовок", "description": "Старое описание."},
        "ACH_MODERN_ONE": {"title": "Современный заголовок", "description": ""},
    }
    result = apply_translations(data, translations)
    assert result.ok, result.errors
    actions = {(c.key, c.field): c.action for c in result.changes}
    assert actions[("ACH_LEGACY_ONE", "title")] == "skipped_legacy"
    assert actions[("ACH_LEGACY_ONE", "description")] == "skipped_legacy"
    assert actions[("ACH_MODERN_ONE", "title")] == "added"
    assert result.verification.verified_changes == 1
    assert any("legacy" in w.lower() or "обычная строка" in w.lower() for w in result.warnings)
    rebuilt = SteamSchema(parse_kv_binary(result.data))
    assert rebuilt.find_item("ACH_LEGACY_ONE").title.kind == "legacy_string"
    assert rebuilt.find_item("ACH_LEGACY_ONE").title.existing_text("english") == "Old Title"

    converted = apply_translations(data, translations, allow_legacy_conversion=True)
    assert converted.ok, converted.errors
    actions2 = {(c.key, c.field): c.action for c in converted.changes}
    assert actions2[("ACH_LEGACY_ONE", "title")] == "converted"
    assert actions2[("ACH_LEGACY_ONE", "description")] == "converted"
    assert converted.verification.verified_changes == 3
    rebuilt2 = SteamSchema(parse_kv_binary(converted.data))
    legacy = rebuilt2.find_item("ACH_LEGACY_ONE")
    assert legacy.title.kind == "map"
    assert legacy.title.existing_text("english") == "Old Title"
    assert legacy.title.existing_text("russian") == "Старый заголовок"
    assert legacy.desc.existing_text("russian") == "Старое описание."
    # the file still parses losslessly
    assert serialize_kv_binary(parse_kv_binary(converted.data)) == converted.data


def test_special_characters_and_multiline_translation(demo_bytes):
    text_title = "Ёжик — «ёлка» … 😀"
    text_desc = "Первая строка с «кавычками» и — тире.\nВторая строка: ЁЁЁ ёёё; табы\tи \"двойные кавычки\"."
    around = "Начало " + ("очень длинный текст " * 120) + "конец."
    result = apply_translations(
        demo_bytes,
        {"ACH_NO_RUSSIAN_YET": {"title": text_title, "description": text_desc}},
        target_language="russian",
    )
    assert result.ok, result.errors
    rebuilt = SteamSchema(parse_kv_binary(result.data))
    item = rebuilt.find_item("ACH_NO_RUSSIAN_YET")
    assert item.title.existing_text("russian") == text_title
    assert item.desc.existing_text("russian") == text_desc
    assert len(item.desc.existing_text("russian").encode("utf-8")) > 60
    result2 = apply_translations(demo_bytes, {"ACH_EMPTY_DESC": {"title": around, "description": around}}, target_language="russian")
    assert result2.ok, result2.errors
    rebuilt2 = SteamSchema(parse_kv_binary(result2.data))
    assert rebuilt2.find_item("ACH_EMPTY_DESC").title.existing_text("russian") == around
    assert len(around.encode("utf-8")) > 2000  # no 127/128-byte limit


def test_untouched_non_utf8_bytes_stay_raw_after_edit(demo_bytes):
    result = apply_translations(demo_bytes, {"ACH_FIRST_STEP": {"title": "Первый шаг", "description": ""}})
    assert result.ok
    assert b"\x01italian\x00Besch\xfctzerinstinkt\x00" in result.data
    assert "Beschützerinstinkt".encode("utf-8") not in result.data
    rebuilt = SteamSchema(parse_kv_binary(result.data))
    assert rebuilt.find_item("ACH_LEGACY_NOTES").title.existing_text("italian") == "Beschützerinstinkt"


def test_verification_rejects_unexpected_mutation_and_wrong_text(demo_bytes):
    original = parse_kv_binary(demo_bytes)
    # mutate a non-allowed field
    mutated = parse_kv_binary(demo_bytes)
    schema = SteamSchema(mutated)
    schema.find_item("ACH_FIRST_STEP").title.map_obj.set_string("german", "Manipuliert")
    report = _verify(original, mutated, [])
    assert report.ok is False
    assert any("Неожиданное изменение" in e for e in report.errors)

    # expected change recorded but actual text differs
    mutated2 = parse_kv_binary(demo_bytes)
    schema2 = SteamSchema(mutated2)
    slot = schema2.find_item("ACH_FIRST_STEP").title
    slot.set_text("russian", "Не тот текст")
    path = slot.map_path
    report2 = _verify(original, mutated2, [(path, "russian", "Ожидаемый текст")])
    assert report2.ok is False
    assert report2.expected_changes == 1 and report2.verified_changes == 0


def test_apply_translations_handles_malformed_input():
    result = apply_translations(b"not a schema", {"A": {"title": "x"}})
    assert result.ok is False
    assert result.data is None
    assert result.errors and "бинарной схемой" in result.errors[0]

    # NUL in translation is rejected cleanly by returning an error? set_text raises KVError
    from achlocalizer.core.kv import KVError

    with pytest.raises(KVError):
        apply_translations(build_demo_schema(), {"ACH_FIRST_STEP": {"title": "bad\x00", "description": ""}})


def test_validate_bytes(demo_bytes):
    report = validate_bytes(demo_bytes, path="UserGameStatsSchema_999001.bin")
    assert report["ok"] is True
    assert report["app_id"] == "999001"
    assert report["achievements"] == 7
    assert report["lossless_roundtrip"] is True
    assert report["errors"] == []
    assert report["sha256"]

    bad = validate_bytes(b"\x00oops")
    assert bad["ok"] is False
    assert bad["errors"]

    no_trailer = build_demo_schema(trailer=b"")
    rep2 = validate_bytes(no_trailer)
    assert rep2["ok"] is True
    assert rep2["lossless_roundtrip"] is True
    assert any("END" in w for w in rep2["warnings"])

    # file without any stats entries
    empty = build_schema(app_id="999009", gamename="Empty", achievements=[])
    rep3 = validate_bytes(empty)
    assert rep3["ok"] is True
    # our builder still creates an empty stats object -> warning only when stats absent entirely
    assert rep3["achievements"] == 0


def test_diff_schemas(demo_bytes):
    result = apply_translations(demo_bytes, {"ACH_FIRST_STEP": {"title": "Первый шаг", "description": ""}})
    diff = diff_schemas(demo_bytes, result.data)
    assert diff["ok"] is True
    assert diff["binary_equal"] is False
    assert diff["added"] == []
    assert diff["removed"] == []
    assert diff["a"]["achievements"] == 7
    changes = [c for c in diff["changed"] if c["key"] == "ACH_FIRST_STEP" and c["field"] == "title" and c["language"] == "russian"]
    assert changes == [{"key": "ACH_FIRST_STEP", "field": "title", "language": "russian", "old": None, "new": "Первый шаг"}]
    same = diff_schemas(demo_bytes, demo_bytes)
    assert same["binary_equal"] is True
    assert same["changed"] == []


