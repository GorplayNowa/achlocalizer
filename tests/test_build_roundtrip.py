"""End-to-end build round-trip tests: BIN → internal → BIN and BIN → CSV → RU → CSV → BIN."""

from __future__ import annotations

import csv
import io
import os
import random

import pytest

from conftest import steam_schema_path
from helpers import build_demo_schema
from achlocalizer.core.kv import diff_kv, parse_kv_binary, serialize_kv_binary
from achlocalizer.core.schema import (
    SteamSchema,
    apply_translations,
    diff_schemas,
    validate_bytes,
)
from achlocalizer.formats import export_document, load_csv
from achlocalizer.localization.project import LocalizationProject


def _rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def _save_rows(rows: list[dict[str, str]], path) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def test_bin_internal_bin_byte_identical(demo_bytes):
    project = LocalizationProject.from_schema_bytes(demo_bytes)
    result = project.build(demo_bytes)
    assert result.ok, result.errors
    assert result.data == demo_bytes
    assert result.identical_to_original is True
    assert result.changes and all(c.action == "unchanged" for c in result.changes)
    assert result.verification.ok and result.verification.expected_changes == 0
    # direct parse -> serialize is lossless as well
    assert serialize_kv_binary(parse_kv_binary(demo_bytes)) == demo_bytes


def test_bin_csv_russian_csv_bin_full_flow(tmp_path, demo_bytes):
    project = LocalizationProject.from_schema_bytes(demo_bytes)
    csv_path = tmp_path / "translations.csv"
    export_document(project, str(csv_path))
    rows = _rows(csv_path.read_text(encoding="utf-8-sig"))
    assert len(rows) == 16

    # Simulate a translator working in a spreadsheet on a copy of the CSV.
    by_slot = {(r["key"], r["field"]): r for r in rows}
    new_title = "Первый шаг — «Ёжик» уже здесь!"
    new_desc = "Пройдите обучающую главу.\nВторая строка: тире — и кавычки «так»."
    long_new = ("Очень длинный перевод с ёлками и ЁЖЕМ — " * 40).strip()
    by_slot[("ACH_FIRST_STEP", "title")]["translation"] = new_title
    by_slot[("ACH_FIRST_STEP", "description")]["translation"] = new_desc
    by_slot[("ACH_EMPTY_DESC", "description")]["translation"] = "Теперь описание есть."
    by_slot[("ACH_NO_RUSSIAN_YET", "title")]["translation"] = long_new
    by_slot[("ACH_NO_RUSSIAN_YET", "description")]["translation"] = "Врата открыты — входите."
    # Existing Russian cells: some cleared (must not overwrite!), one deliberately changed.
    by_slot[("ACH_ALCHEMIST", "title")]["translation"] = ""  # empty must not erase existing Russian
    by_slot[("ACH_EMPTY_DESC", "title")]["translation"] = ""  # stays untranslated
    by_slot[("ACH_LONG_TEXT", "title")]["translation"] = "Вся история целиком (исправлено)"

    # Partial file: drop one row entirely (must not affect it), shuffle, add unknown + conflict.
    rows = [r for r in rows if not (r["key"] == "ACH_FIRST_STEP" and r["field"] == "description" and False)]
    rows = [r for r in rows if r["key"] != "ACH_LONG_TEXT" or r["field"] != "description"]
    unknown_row = dict(by_slot[("ACH_FIRST_STEP", "title")])
    unknown_row["key"] = "ACH_DOES_NOT_EXIST"
    unknown_row["api_name"] = "ACH_DOES_NOT_EXIST"
    unknown_row["internal_id"] = ""
    unknown_row["translation"] = "Неизвестный ID"
    conflict_row = dict(by_slot[("ACH_FIRST_STEP", "title")])
    conflict_row["translation"] = "Конфликтующий вариант"
    rows.extend([unknown_row, conflict_row])
    random.Random(42).shuffle(rows)
    # keep the conflicting duplicate after the original row so the original value is kept
    rows = [r for r in rows if r.get("translation") != conflict_row["translation"]]
    rows.append(conflict_row)
    edited_path = tmp_path / "translations_edited.csv"
    _save_rows(rows, edited_path)

    # Import into a fresh project (as the CLI would do after `extract` + `import`).
    working = LocalizationProject.from_schema_bytes(demo_bytes)
    report = working.import_file(str(edited_path))
    assert report.ok, report.errors
    assert report.applied == 6  # first title/desc, empty desc, no_russian title/desc, long title
    assert report.skipped_empty == 7  # cleared cells and fields that have no translation yet
    assert report.unchanged >= 1
    assert len(report.unknown) == 1 and report.unknown[0]["key"] == "ACH_DOES_NOT_EXIST"
    assert len(report.conflicts) == 1 and report.conflicts[0]["kept"] == new_title

    first = working.item_by_key("ACH_FIRST_STEP")
    assert first.title.translation == new_title
    assert first.desc.translation == new_desc
    assert working.item_by_key("ACH_ALCHEMIST").title.translation == "«Утро» алхимика — Ёж и Ко"
    assert working.item_by_key("ACH_LONG_TEXT").desc.translation.startswith("Доберитесь")
    assert working.item_by_key("ACH_LONG_TEXT").title.translation == "Вся история целиком (исправлено)"

    # Build and verify.
    result, build_report = working.build_with_report(demo_bytes)
    assert result.ok, result.errors
    assert result.data is not None
    assert result.verification.ok
    assert build_report["project_checks"]["original_mismatches"] == []
    assert build_report["changed"] == 6
    built = result.data

    # 1. Re-read the binary independently and check every changed field.
    built_schema = SteamSchema(parse_kv_binary(built))
    orig_schema = SteamSchema(parse_kv_binary(demo_bytes))
    changed_expected = {
        ("ACH_FIRST_STEP", "title"): new_title,
        ("ACH_FIRST_STEP", "description"): new_desc,
        ("ACH_EMPTY_DESC", "description"): "Теперь описание есть.",
        ("ACH_NO_RUSSIAN_YET", "title"): long_new,
        ("ACH_NO_RUSSIAN_YET", "description"): "Врата открыты — входите.",
        ("ACH_LONG_TEXT", "title"): "Вся история целиком (исправлено)",
    }
    for (key, field), expected in changed_expected.items():
        slot = getattr(built_schema.find_item(key), "desc" if field == "description" else "title")
        assert slot.existing_text("russian") == expected

    # 2. Every other field in every language is identical to the original.
    for item in orig_schema.items:
        new_item = built_schema.find_item(item.key)
        for field_name, old_slot in (("title", item.title), ("description", getattr(item, "desc", None))):
            if old_slot is None:
                continue
            new_slot = getattr(new_item, "desc" if field_name == "description" else "title")
            for lang in set(old_slot.languages()) | set(new_slot.languages()):
                if (item.key, field_name) in changed_expected and lang == "russian":
                    continue
                assert new_slot.existing_text(lang) == old_slot.existing_text(lang), (item.key, field_name, lang)
    # empty cells did not erase existing Russian
    assert built_schema.find_item("ACH_ALCHEMIST").title.existing_text("russian") == "«Утро» алхимика — Ёж и Ко"
    assert built_schema.find_item("ACH_LONG_TEXT").desc.existing_text("russian").startswith("Доберитесь")
    assert built_schema.find_item("ACH_EMPTY_DESC").title.existing_text("russian") is None
    # untouched legacy cp1252 / WIDESTRING values survive
    assert built_schema.find_item("ACH_LEGACY_NOTES").title.existing_text("italian") == "Beschützerinstinkt"
    assert b"Besch\xfctzerinstinkt\x00" in built
    assert built_schema.find_item("ACH_LEGACY_NOTES").desc.existing_text("spanish") == "Título ancho — тест"

    # 3. Raw binary diff contains ONLY the expected six paths (nothing else moved or changed).
    diffs = diff_kv(parse_kv_binary(demo_bytes), parse_kv_binary(built))
    expected_paths = {
        ("stats", "0", "bits", "0", "display", "name", "russian"),
        ("stats", "0", "bits", "0", "display", "desc", "russian"),
        ("stats", "0", "bits", "2", "display", "desc", "russian"),
        ("stats", "0", "bits", "4", "display", "name", "russian"),
        ("stats", "0", "bits", "4", "display", "desc", "russian"),
        ("stats", "0", "bits", "3", "display", "name", "russian"),
    }
    assert {d.path for d in diffs} == expected_paths
    assert all(d.kind in ("value", "added") for d in diffs)
    # lossless serialization of the built file and validity report
    assert serialize_kv_binary(parse_kv_binary(built)) == built
    v = validate_bytes(built)
    assert v["ok"] is True and v["lossless_roundtrip"] is True
    # diff_schemas sees only the Russian changes
    semantic = diff_schemas(demo_bytes, built)
    assert semantic["added"] == [] and semantic["removed"] == []
    assert len(semantic["changed"]) == 6
    assert all(c["language"] == "russian" for c in semantic["changed"])

    # 4. Re-import from the built file: a fresh project sees the new Russian and is stable.
    rebuilt_project = LocalizationProject.from_schema_bytes(built)
    assert rebuilt_project.item_by_key("ACH_FIRST_STEP").title.translation == new_title
    assert rebuilt_project.item_by_key("ACH_FIRST_STEP").title.changed is False
    second = rebuilt_project.build(built)
    assert second.ok and second.data == built and second.identical_to_original is True
    # 5. Idempotence: building the same project again against the original yields identical bytes.
    third = working.build(demo_bytes)
    assert third.data == built
    # 6. Export the working project to wide CSV too and re-import: no changes.
    wide_path = tmp_path / "wide_after.csv"
    export_document(working, str(wide_path), layout="wide")
    again = LocalizationProject.from_schema_bytes(built)
    rep2 = again.import_file(str(wide_path))
    assert rep2.ok and rep2.applied == 0, (rep2.applied, rep2.errors)
    # write the built file and verify re-reading it from disk
    out_path = tmp_path / "UserGameStatsSchema_999001.bin"
    out_path.write_bytes(built)
    assert out_path.read_bytes() == built


def test_adding_a_brand_new_language_to_a_schema_without_it():
    data = build_demo_schema(
        app_id="999004",
        gamename="No Russian Here",
        achievements=[
            {"name": "ACH_A", "title": {"english": "Alpha"}, "desc": {"english": "First letter"}},
            {"name": "ACH_B", "title": {"english": "Beta", "german": "Beta DE"}, "desc": {"english": "Second letter"}},
        ],
        groups=[],
        extra_stats=[],
        root_extra={},
    )
    project = LocalizationProject.from_schema_bytes(data, target_language="russian")
    assert "russian" not in [lang.lower() for lang in SteamSchema(parse_kv_binary(data)).language_codes()]
    project.item_by_key("ACH_A").title.translation = "Альфа"
    project.item_by_key("ACH_A").desc.translation = "Первая буква"
    project.item_by_key("ACH_B").title.translation = "Бета"
    project.item_by_key("ACH_B").desc.translation = "Вторая буква"
    result = project.build(data)
    assert result.ok, result.errors
    rebuilt = SteamSchema(parse_kv_binary(result.data))
    assert rebuilt.find_item("ACH_A").title.existing_text("russian") == "Альфа"
    assert rebuilt.find_item("ACH_B").title.existing_text("german") == "Beta DE"
    assert rebuilt.find_item("ACH_B").title.existing_text("english") == "Beta"
    assert "russian" in rebuilt.language_codes()
    # another language works the same way (no hard-coded Russian)
    project2 = LocalizationProject.from_schema_bytes(data, target_language="turkish")
    project2.item_by_key("ACH_A").title.translation = "Alfa"
    result2 = project2.build(data)
    assert result2.ok
    assert SteamSchema(parse_kv_binary(result2.data)).find_item("ACH_A").title.existing_text("turkish") == "Alfa"


# ----------------------------------------------------------------------
# real Steam schemas (read-only copies in tmp_path)
# ----------------------------------------------------------------------
REAL_620 = steam_schema_path("620")
REAL_8850 = steam_schema_path("8850")
REAL_480 = steam_schema_path("480")


@pytest.mark.skipif(REAL_620 is None, reason="real Steam schema 620 not installed")
def test_real_portal2_roundtrip(tmp_path):
    original = open(REAL_620, "rb").read()
    # 1. lossless internal roundtrip
    project = LocalizationProject.from_schema_bytes(original, path=REAL_620)
    schema = SteamSchema(parse_kv_binary(original), path=REAL_620)
    assert project.app_id == "620"
    assert len(project.achievements) == 51
    assert len(project.groups) == 2
    result = project.build(original)
    assert result.ok and result.data == original and result.identical_to_original

    # 2. CSV flow on a copy: edit a few Russian fields
    csv_path = tmp_path / "portal2.csv"
    export_document(project, str(csv_path))
    rows = _rows(csv_path.read_text(encoding="utf-8-sig"))
    target_keys = ["ACH.SURVIVE_CONTAINER_RIDE", "ACH.LASER", "ACH.WAKE_UP"]
    new_values = {
        ("ACH.SURVIVE_CONTAINER_RIDE", "title"): "Пробуждение — «Ёж» и Ёлка",
        ("ACH.SURVIVE_CONTAINER_RIDE", "description"): "Переживите ручное вскрытие камер — и не забудьте про ёлку!",
        ("ACH.LASER", "title"): "Несгибаемая (проверено)",
        ("ACH.WAKE_UP", "description"): "Многострочный перевод:\nвторая строка с — тире.",
    }
    for row in rows:
        slot = (row["key"], row["field"])
        if slot in new_values:
            row["translation"] = new_values[slot]
    rows.reverse()
    edited = tmp_path / "portal2_edited.csv"
    _save_rows(rows, edited)
    working = LocalizationProject.from_schema_bytes(original, path=REAL_620)
    report = working.import_file(str(edited))
    assert report.ok, report.errors
    assert report.applied == 4
    built_result = working.build(original)
    assert built_result.ok, built_result.errors
    built = built_result.data
    rebuilt = SteamSchema(parse_kv_binary(built), path=REAL_620)
    for (key, field), text in new_values.items():
        slot = getattr(rebuilt.find_item(key), "desc" if field == "description" else "title")
        assert slot.existing_text("russian") == text
    # all other Russian texts and all other languages stayed the same
    orig_schema = schema
    for item in orig_schema.items:
        new_item = rebuilt.find_item(item.key)
        for field_name, old_slot in (("title", item.title), ("description", getattr(item, "desc", None))):
            if old_slot is None:
                continue
            new_slot = getattr(new_item, "desc" if field_name == "description" else "title")
            for lang in set(old_slot.languages()) | set(new_slot.languages()):
                if (item.key, field_name) in new_values and lang == "russian":
                    continue
                assert new_slot.existing_text(lang) == old_slot.existing_text(lang)
    # only the 4 intended paths differ in the raw tree
    diffs = diff_kv(parse_kv_binary(original), parse_kv_binary(built))
    assert len(diffs) == 4
    assert all(d.kind == "value" for d in diffs)
    # stats/progress fields are untouched
    def stats_without_texts(doc):
        stats = doc.root.get_object("stats")
        return [(e.key, e.value.type) for e in stats.entries]

    assert stats_without_texts(parse_kv_binary(original)) == stats_without_texts(parse_kv_binary(built))
    # the original file on disk was never modified
    assert open(REAL_620, "rb").read() == original


@pytest.mark.skipif(REAL_8850 is None, reason="real Steam schema 8850 not installed")
def test_real_non_utf8_schema_preserves_raw_bytes():
    original = open(REAL_8850, "rb").read()
    schema = SteamSchema(parse_kv_binary(original), path=REAL_8850)
    non_utf8 = schema.non_utf8_strings()
    assert len(non_utf8) == 1 and "Besch" in non_utf8[0]["text"]
    project = LocalizationProject.from_schema_bytes(original, path=REAL_8850)
    # translation-independent: project must build byte-identically when nothing changed
    assert project.build(original).data == original
    # change one unrelated field
    project.achievements[0].title.translation = "Проверка — ё/Ё"
    result = project.build(original)
    assert result.ok, result.errors
    assert result.verification.verified_changes == 1
    assert b"Besch\xfctzerinstinkt\x00" in result.data  # legacy bytes stay exactly as they were
    assert result.data.count(b"Besch\xfctzerinstinkt\x00") == original.count(b"Besch\xfctzerinstinkt\x00")
    rebuilt_schema = SteamSchema(parse_kv_binary(result.data), path=REAL_8850)
    assert rebuilt_schema.non_utf8_strings() == non_utf8


@pytest.mark.skipif(REAL_480 is None, reason="real Steam schema 480 not installed")
def test_real_legacy_schema_skips_plain_string_display():
    original = open(REAL_480, "rb").read()
    schema = SteamSchema(parse_kv_binary(original), path=REAL_480)
    assert schema.summary()["legacy_display_achievements"] >= 1
    legacy_keys = [a.key for a in schema.achievements if a.title.kind == "legacy_string" or a.desc.kind == "legacy_string"]
    translations = {key: {"title": "Переведённая строка", "description": "Описание"} for key in legacy_keys}
    result = apply_translations(original, translations)
    assert result.ok, result.errors
    assert result.identical_to_original is True  # all requested fields are legacy → skipped
    assert all(c.action in ("skipped_legacy", "unchanged") for c in result.changes)
    assert any("legacy" in w.lower() or "обычная строка" in w.lower() for w in result.warnings)
