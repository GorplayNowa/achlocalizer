"""Tests for project state, CSV/JSON/YAML formats and import rules."""

from __future__ import annotations

import csv
import io
import json

import pytest

from helpers import build_demo_schema
from achlocalizer.formats import (
    FLAT_COLUMNS,
    WIDE_COLUMNS,
    TranslationFormatError,
    dumps_csv_flat,
    dumps_csv_wide,
    dumps_json,
    export_document,
    export_yaml,
    load_csv,
    load_json,
    load_yaml,
)
from achlocalizer.localization.project import LocalizationProject


def _project(data: bytes, **kwargs) -> LocalizationProject:
    return LocalizationProject.from_schema_bytes(data, **kwargs)


def _read_csv_rows(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def _write_csv_rows(rows: list[dict[str, str]], path, *, encoding="utf-8-sig", delimiter=",", fieldnames=None, columns=None) -> None:
    with open(path, "w", encoding=encoding, newline="") as fh:
        names = fieldnames or (list(rows[0].keys()) if rows else [])
        writer = csv.writer(fh, delimiter=delimiter)
        writer.writerow(names)
        for row in rows:
            writer.writerow([row.get(n, "") for n in names])


@pytest.fixture
def project(demo_bytes) -> LocalizationProject:
    return _project(demo_bytes)


# ======================================================================
# project basics
# ======================================================================
def test_project_from_schema_states(project):
    stats = project.stats()
    assert stats["items"] == 9
    assert stats["achievements"] == 7
    assert stats["groups"] == 2
    assert stats["fields_total"] == 16
    assert stats["fields_translated"] == 5
    assert stats["fields_untranslated"] == 11
    assert stats["fields_unsupported"] == 0
    assert stats["items_changed"] == 0

    first = project.item_by_key("ACH_FIRST_STEP")
    assert first.title.original == "First Step"
    assert first.title.translation == ""
    assert first.title.status == "untranslated"
    assert first.title.changed is False
    assert first.internal_id == "stats/0/bits/0"

    alch = project.item_by_key("ACH_ALCHEMIST")
    assert alch.title.translation == "«Утро» алхимика — Ёж и Ко"
    assert alch.title.status == "translated"
    assert alch.title.changed is False
    assert alch.status == "complete"

    empty = project.item_by_key("ACH_EMPTY_DESC")
    assert empty.desc.original == ""
    assert empty.desc.status == "untranslated"
    assert empty.status == "untranslated"

    group = project.item_by_key("__group__/1")
    assert group.kind == "group"
    assert group.internal_id == "groups/1"
    assert group.desc is None
    assert group.title.translation == "Основы"
    assert group.status == "complete"
    assert project.item_by_key("__group__/2").status == "untranslated"

    # editing changes status and change marker
    first.title.translation = "Первый шаг"
    assert first.title.status == "translated"
    assert first.title.changed is True
    assert first.status == "partial"
    assert first.changed is True
    first.desc.translation = "Пройдите обучающую главу."
    assert first.status == "complete"
    # translation equal to source is marked but considered done
    junk = project.item_by_key("ACH_JUNK_VALUE")
    junk.title.translation = junk.title.original
    assert junk.title.status == "same_as_source"
    assert junk.title.done is True
    # clearing a translation makes it dirty vs schema
    alch.title.translation = ""
    assert alch.title.status == "untranslated"
    assert alch.title.changed is True


def test_project_json_save_load_roundtrip(tmp_path, project):
    project.item_by_key("ACH_FIRST_STEP").title.translation = "Первый шаг — «ёлка»"
    project.item_by_key("ACH_FIRST_STEP").desc.translation = "Описание\nв две строки"
    path = tmp_path / "project.json"
    project.save(str(path))
    loaded = LocalizationProject.load(str(path))
    assert loaded.app_id == project.app_id
    assert loaded.gamename == project.gamename
    assert loaded.source_language == "english"
    assert loaded.target_language == "russian"
    assert loaded.schema_sha256 == project.schema_sha256
    for key in ("ACH_FIRST_STEP", "ACH_ALCHEMIST", "ACH_JUNK_VALUE", "ACH_LEGACY_NOTES", "__group__/1", "__group__/2"):
        a, b = project.item_by_key(key), loaded.item_by_key(key)
        assert a.title.to_dict() == b.title.to_dict()
        if a.desc is not None:
            assert a.desc.to_dict() == b.desc.to_dict()
    assert loaded.item_by_key("ACH_FIRST_STEP").title.changed is True
    assert loaded.item_by_key("ACH_ALCHEMIST").title.changed is False
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["format"] == "achlocievement-localization"
    assert raw["format_version"] == 1
    assert raw["stats"]["items"] == 9
    assert "existing_in_schema" in raw["items"][0]["title"]


def test_project_can_be_loaded_from_simple_mapping_dict():
    project = LocalizationProject.from_dict(
        {"app_id": "999001", "items": [{"key": "ACH_FIRST_STEP", "api_name": "ACH_FIRST_STEP", "title": "Первый шаг"}]}
    )
    item = project.item_by_key("ACH_FIRST_STEP")
    assert item is not None
    assert item.title.translation == "Первый шаг"
    assert item.desc is not None and item.desc.translation == ""
    assert item.internal_id == ""

    simple = LocalizationProject.from_dict(
        {
            "app_id": "999001",
            "gamename": "Clockwork Citadel (synthetic)",
            "ACH_FIRST_STEP": "Первый шаг",
            "ACH_EMPTY_DESC": {"title": "Наблюдатель", "description": "Описание"},
        }
    )
    assert simple.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"
    assert simple.item_by_key("ACH_EMPTY_DESC").desc.translation == "Описание"


def test_check_against_schema_detects_differences(demo_bytes):
    project = _project(demo_bytes)
    checks = project.check_against_schema(demo_bytes)
    assert checks["schema_ok"] is True
    assert checks["app_id_matches"] is True
    assert checks["schema_sha256_matches"] is True
    assert checks["missing_in_schema"] == []
    assert checks["not_in_project"] == []
    assert checks["original_mismatches"] == []

    other = build_demo_schema(app_id="620", gamename="Other")
    checks2 = project.check_against_schema(other)
    assert checks2["app_id_matches"] is False
    assert checks2["schema_changed_since_extraction"] is True

    # remove a project item -> reported as not in project; add a fake item -> missing
    project.items = [it for it in project.items if it.key != "ACH_FIRST_STEP"]
    from achlocalizer.localization.project import FieldState, ProjectItem

    project.items.append(
        ProjectItem(key="FAKE", api_name="FAKE", internal_id="stats/0/bits/99", title=FieldState(original="x"))
    )
    project.reindex()
    checks3 = project.check_against_schema(demo_bytes)
    assert checks3["missing_in_schema"] == ["FAKE"]
    assert checks3["not_in_project"] == ["ACH_FIRST_STEP"]


# ======================================================================
# CSV export
# ======================================================================
def test_csv_flat_export_header_and_rows(project):
    text = dumps_csv_flat(project)
    assert text.startswith("\ufeff") is False  # dumps_* returns plain text; files are saved with BOM
    rows = _read_csv_rows(text)
    assert list(rows[0].keys()) == FLAT_COLUMNS
    assert len(rows) == 16
    first_title = [r for r in rows if r["key"] == "ACH_FIRST_STEP" and r["field"] == "title"][0]
    assert first_title == {
        "app_id": "999001",
        "key": "ACH_FIRST_STEP",
        "api_name": "ACH_FIRST_STEP",
        "internal_id": "stats/0/bits/0",
        "field": "title",
        "source_language": "english",
        "target_language": "russian",
        "original": "First Step",
        "translation": "",
        "status": "untranslated",
        "changed": "no",
    }
    alch = [r for r in rows if r["key"] == "ACH_ALCHEMIST" and r["field"] == "title"][0]
    assert alch["translation"] == "«Утро» алхимика — Ёж и Ко"
    assert alch["status"] == "translated"
    group_rows = [r for r in rows if r["key"] == "__group__/1"]
    assert len(group_rows) == 1 and group_rows[0]["field"] == "title" and group_rows[0]["internal_id"] == "groups/1"
    # long text survives CSV quoting
    long_row = [r for r in rows if r["key"] == "ACH_LONG_TEXT" and r["field"] == "description"][0]
    assert len(long_row["original"]) > 120 and len(long_row["translation"]) > 150


def test_csv_wide_export(project):
    text = dumps_csv_wide(project)
    rows = _read_csv_rows(text)
    assert list(rows[0].keys()) == WIDE_COLUMNS
    assert len(rows) == 9
    first = [r for r in rows if r["key"] == "ACH_FIRST_STEP"][0]
    assert first["title_original"] == "First Step"
    assert first["title_translation"] == ""
    assert first["title_status"] == "untranslated"
    assert first["description_original"] == "Complete the tutorial chapter."
    group = [r for r in rows if r["key"] == "__group__/1"][0]
    assert group["title_translation"] == "Основы"
    assert group["description_original"] == "" and group["description_translation"] == ""
    assert first["changed"] == "no"


def test_export_document_selects_format(tmp_path, project):
    csv_path = tmp_path / "a.csv"
    assert export_document(project, str(csv_path)) == "csv"
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel
    wide_path = tmp_path / "wide.csv"
    assert export_document(project, str(wide_path), layout="wide") == "csv"
    assert "title_original" in wide_path.read_text(encoding="utf-8-sig").splitlines()[0]
    json_path = tmp_path / "a.json"
    assert export_document(project, str(json_path)) == "json"
    assert json.loads(json_path.read_text(encoding="utf-8"))["app_id"] == "999001"
    yaml_path = tmp_path / "a.yaml"
    assert export_document(project, str(yaml_path)) == "yaml"
    yaml_text = yaml_path.read_text(encoding="utf-8")
    assert "«Утро» алхимика — Ёж и Ко" in yaml_text  # unicode is not escaped
    with pytest.raises(TranslationFormatError):
        export_document(project, str(tmp_path / "bad.xml"), fmt="xml")


# ======================================================================
# CSV import: round trip and matching rules
# ======================================================================
def test_csv_flat_roundtrip_imports_without_changes(tmp_path, demo_bytes, project):
    csv_path = tmp_path / "flat.csv"
    export_document(project, str(csv_path))
    fresh = _project(demo_bytes)
    report = fresh.import_file(str(csv_path))
    assert report.ok, report.errors
    assert report.format == "csv-flat"
    assert report.edits_total == 16
    assert report.applied == 0
    assert report.unchanged == 5
    assert report.skipped_empty == 11
    assert report.unknown == []
    assert report.conflicts == []
    assert report.original_mismatches == []


def test_csv_wide_roundtrip_imports_without_changes(tmp_path, demo_bytes, project):
    csv_path = tmp_path / "wide.csv"
    export_document(project, str(csv_path), layout="wide")
    fresh = _project(demo_bytes)
    report = fresh.import_file(str(csv_path))
    assert report.ok, report.errors
    assert report.format == "csv-wide"
    assert report.applied == 0
    assert report.unchanged == 5
    assert report.unknown == []  # group rows have empty description -> ignored
    assert report.skipped_empty >= 11


def test_fully_translated_roundtrip_and_reordered_rows(tmp_path, demo_bytes):
    project = _project(demo_bytes)
    for item in project.items:
        if item.kind == "achievement":
            if not item.title.translation:
                item.title.translation = "ПЕРЕВОД: " + item.title.original
            if not item.desc.translation:
                item.desc.translation = "ОПИСАНИЕ: " + item.desc.original
        elif not item.title.translation:
            item.title.translation = "ГРУППА: " + item.title.original
    csv_path = tmp_path / "full.csv"
    export_document(project, str(csv_path))
    rows = _read_csv_rows(csv_path.read_text(encoding="utf-8-sig"))
    rows.reverse()  # reordered rows must not matter
    for row in rows:
        row["original"] = ""  # missing original columns must not matter
    rows.insert(3, dict(rows[0]))  # identical duplicate
    _write_csv_rows(rows, csv_path)
    fresh = _project(demo_bytes)
    report = fresh.import_file(str(csv_path))
    assert report.ok
    assert report.applied == 11  # 5 strings already equal to the schema text are 'unchanged'
    assert report.unchanged == 5
    assert report.duplicates == 1
    assert report.conflicts == []
    assert fresh.item_by_key("ACH_FIRST_STEP").title.translation == "ПЕРЕВОД: First Step"
    assert fresh.item_by_key("ACH_FIRST_STEP").desc.translation == "ОПИСАНИЕ: Complete the tutorial chapter."
    assert fresh.item_by_key("__group__/2").title.translation == "ГРУППА: Secrets"
    assert fresh.item_by_key("ACH_ALCHEMIST").title.translation == "«Утро» алхимика — Ёж и Ко"
    assert fresh.item_by_key("ACH_LONG_TEXT").desc.translation.startswith("Доберитесь")


def test_empty_translations_never_overwrite_existing(tmp_path, demo_bytes, project):
    path = tmp_path / "empty.csv"
    _write_csv_rows(
        [
            {"key": "ACH_ALCHEMIST", "field": "title", "translation": ""},
            {"key": "ACH_ALCHEMIST", "field": "description", "translation": "   "},
            {"key": "ACH_LONG_TEXT", "field": "description", "translation": ""},
            {"key": "ACH_FIRST_STEP", "field": "title", "translation": "Первый шаг"},
        ],
        path,
        fieldnames=["key", "field", "translation"],
    )
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 1
    assert report.skipped_empty == 3
    alch = project.item_by_key("ACH_ALCHEMIST")
    assert alch.title.translation == "«Утро» алхимика — Ёж и Ко"
    assert alch.title.status == "translated"
    assert alch.title.changed is False
    assert project.item_by_key("ACH_LONG_TEXT").desc.translation.startswith("Доберитесь")
    # building with the empty cells must keep the original Russian text
    from achlocalizer.core.schema import SteamSchema, apply_translations
    from achlocalizer.core.kv import parse_kv_binary

    result = apply_translations(
        build_demo_schema(),
        {"ACH_ALCHEMIST": {"title": "", "description": ""}, "ACH_FIRST_STEP": {"title": "Первый шаг", "description": ""}},
    )
    assert result.ok
    rebuilt = SteamSchema(parse_kv_binary(result.data))
    assert rebuilt.find_item("ACH_ALCHEMIST").title.existing_text("russian") == "«Утро» алхимика — Ёж и Ко"
    assert rebuilt.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг"


def test_import_by_internal_id_and_conflicting_ids(tmp_path, demo_bytes, project):
    path = tmp_path / "by_id.csv"
    _write_csv_rows(
        [
            {"key": "SOME_RENAMED_KEY", "internal_id": "stats/0/bits/4", "field": "title", "translation": "По внутреннему пути"},
            {"key": "ACH_FIRST_STEP", "internal_id": "stats/0/bits/4", "field": "description", "translation": "Конфликт ID"},
            {"key": "", "api_name": "ACH_EMPTY_DESC", "field": "title", "translation": "По API-имени"},
            {"key": "NOPE", "field": "title", "translation": "Неизвестно"},
        ],
        path,
        fieldnames=["key", "api_name", "internal_id", "field", "translation"],
    )
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 2
    # key ACH_FIRST_STEP -> bits/0, internal_id bits/4 -> ACH_NO_RUSSIAN_YET: conflicting, rejected
    assert len(report.unknown) == 2
    assert report.unknown[0]["key"] == "ACH_FIRST_STEP" and report.unknown[0]["reason"] == "conflicting_ids"
    assert report.unknown[1]["key"] == "NOPE" and report.unknown[1]["reason"] == "unknown_id"
    assert project.item_by_key("ACH_NO_RUSSIAN_YET").title.translation == "По внутреннему пути"
    assert project.item_by_key("ACH_FIRST_STEP").desc.translation == ""
    assert project.item_by_key("ACH_EMPTY_DESC").title.translation == "По API-имени"


def test_duplicates_and_conflicts(tmp_path, demo_bytes, project):
    path = tmp_path / "dup.csv"
    _write_csv_rows(
        [
            {"key": "ACH_FIRST_STEP", "field": "title", "translation": "Первый вариант"},
            {"key": "ACH_FIRST_STEP", "field": "title", "translation": "Первый вариант"},
            {"key": "ACH_FIRST_STEP", "field": "title", "translation": "Второй вариант"},
            {"key": "ACH_FIRST_STEP", "field": "description", "translation": "Описание"},
            {"key": "ACH_FIRST_STEP", "field": "description", "translation": "Описание"},
        ],
        path,
        fieldnames=["key", "field", "translation"],
    )
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 2
    assert report.duplicates == 2
    assert len(report.conflicts) == 1
    assert report.conflicts[0]["kept"] == "Первый вариант"
    assert report.conflicts[0]["ignored"] == "Второй вариант"
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый вариант"


def test_original_mismatch_is_reported_but_id_wins(tmp_path, project):
    path = tmp_path / "mismatch.csv"
    _write_csv_rows(
        [
            {"key": "ACH_FIRST_STEP", "field": "title", "original": "OLD ENGLISH TEXT", "translation": "Первый шаг"},
        ],
        path,
        fieldnames=["key", "field", "original", "translation"],
    )
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 1
    assert len(report.original_mismatches) == 1
    assert report.original_mismatches[0]["key"] == "ACH_FIRST_STEP"
    assert report.original_mismatches[0]["expected"] == "First Step"
    assert report.original_mismatches[0]["got"] == "OLD ENGLISH TEXT"
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"


def test_app_id_and_language_mismatch_are_rejected(tmp_path, demo_bytes, project):
    wrong_app = tmp_path / "wrong_app.csv"
    _write_csv_rows(
        [{"app_id": "620", "key": "ACH_FIRST_STEP", "field": "title", "translation": "Чужой файл"}],
        wrong_app,
        fieldnames=["app_id", "key", "field", "translation"],
    )
    report = project.import_file(str(wrong_app))
    assert report.ok is False
    assert any("App ID" in e for e in report.errors)
    assert report.applied == 0
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == ""

    wrong_lang = tmp_path / "wrong_lang.csv"
    _write_csv_rows(
        [{"target_language": "german", "key": "ACH_FIRST_STEP", "field": "title", "translation": "Erster Schritt"}],
        wrong_lang,
        fieldnames=["target_language", "key", "field", "translation"],
    )
    report2 = project.import_file(str(wrong_lang))
    assert report2.ok is False
    assert any("german" in e and "russian" in e for e in report2.errors)
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == ""
    # forced import works
    report3 = project.import_file(str(wrong_lang), allow_language_mismatch=True)
    assert report3.ok
    assert report3.applied == 1
    assert any("не совпадает" in w for w in report3.warnings)


def test_dry_run_does_not_modify_project(tmp_path, project):
    path = tmp_path / "dry.csv"
    _write_csv_rows(
        [{"key": "ACH_FIRST_STEP", "field": "title", "translation": "Первый шаг"}],
        path,
        fieldnames=["key", "field", "translation"],
    )
    report = project.import_file(str(path), dry_run=True)
    assert report.ok and report.applied == 1
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == ""


def test_legacy_fields_are_not_overwritten_by_regular_import(tmp_path, demo_bytes):
    from helpers import build_schema

    data = build_schema(
        app_id="999003",
        gamename="Legacy",
        achievements=[
            {"name": "ACH_LEGACY", "legacy": True, "title": {"english": "Old"}, "desc": {"english": "Old desc"}},
            {"name": "ACH_NEW", "title": {"english": "New"}, "desc": {"english": "New desc"}},
        ],
    )
    project = _project(data)
    legacy = project.item_by_key("ACH_LEGACY")
    assert legacy.title.legacy is True and legacy.title.translatable is False
    assert legacy.title.status == "unsupported"
    assert legacy.status == "unsupported"
    assert project.stats()["fields_unsupported"] == 2

    path = tmp_path / "legacy.csv"
    _write_csv_rows(
        [
            {"key": "ACH_LEGACY", "field": "title", "translation": "Нельзя"},
            {"key": "ACH_LEGACY", "field": "description", "translation": "Тоже нельзя"},
            {"key": "ACH_NEW", "field": "title", "translation": "Можно"},
        ],
        path,
        fieldnames=["key", "field", "translation"],
    )
    report = project.import_file(str(path))
    assert report.ok
    assert report.skipped_unsupported == 2
    assert report.applied == 1
    assert legacy.title.translation == ""
    assert project.item_by_key("ACH_NEW").title.translation == "Можно"
    # and the build keeps legacy untouched while writing the modern one
    result = project.build(data)
    assert result.ok, result.errors
    assert result.verification.verified_changes == 1


# ======================================================================
# third-party CSV variants
# ======================================================================
def test_csv_cp1251_semicolon_with_russian_headers(tmp_path, project):
    path = tmp_path / "third_party.csv"
    content = "ID;Оригинал;Перевод;Комментарий\r\nACH_FIRST_STEP;First Step;Первый шаг — «ёлка»;заметка\r\nACH_EMPTY_DESC;Silent Watcher;Молчаливый наблюдатель;\r\n"
    path.write_bytes(content.encode("cp1251"))
    payload = load_csv(str(path), target_language="russian")
    assert payload.encoding == "cp1251"
    assert payload.format == "csv-sal"
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 2
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг — «ёлка»"
    assert project.item_by_key("ACH_EMPTY_DESC").title.translation == "Молчаливый наблюдатель"


def test_csv_reordered_and_extra_columns_missing_cells(tmp_path, project):
    path = tmp_path / "messy.csv"
    # columns reordered, extra unknown column, tabs as delimiter, header in mixed case, no internal_id
    lines = [
        "Translation\tExtra column\tFIELD\tAPI Name\tKey",
        "Первый шаг\twhatever\ttitle\tACH_FIRST_STEP\tACH_FIRST_STEP",
        "\tignore me\tdescription\tNOT_IN_SCHEMA\tNOT_IN_SCHEMA",  # empty translation -> ignored
        "Описание главы\tx\tDescription\tACH_FIRST_STEP",  # api_name only, key missing cell
        "Новый заголовок\ty\tname\tACH_EMPTY_DESC\tACH_EMPTY_DESC",
    ]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    payload = load_csv(str(path), target_language="russian")
    assert payload.format == "csv-flat"
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 3
    assert report.skipped_empty == 0
    # the row with an unknown ID is reported even though its translation cell is empty
    assert len(report.unknown) == 1
    assert report.unknown[0]["key"] == "NOT_IN_SCHEMA" and report.unknown[0]["reason"] == "unknown_id"
    first = project.item_by_key("ACH_FIRST_STEP")
    assert first.title.translation == "Первый шаг"
    assert first.desc.translation == "Описание главы"
    assert project.item_by_key("ACH_EMPTY_DESC").title.translation == "Новый заголовок"


def test_sal_translation_friendly_csv_with_opis(tmp_path, project):
    path = tmp_path / "sal.csv"
    rows = [
        ["key", "english", "translation", "context"],
        ["ACH_FIRST_STEP", "First Step", "Первый шаг", "First Step"],
        ["ACH_FIRST_STEP_opis", "Complete the tutorial chapter.", "Пройдите обучающую главу.", "Complete"],
        ["ACH_NO_RUSSIAN_YET", "Beyond the Clockwork Gate", "", "empty translation is skipped"],
        ["ACH_EMPTY_DESC", "Silent Watcher", "Молчаливый наблюдатель", ""],
        ["UNKNOWN_ACH", "x", "Неизвестно", ""],
    ]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(rows)
    payload = load_csv(str(path), target_language="russian")
    assert payload.format == "csv-sal"
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 3
    assert report.skipped_empty == 1
    assert len(report.unknown) == 1 and report.unknown[0]["key"] == "UNKNOWN_ACH"
    first = project.item_by_key("ACH_FIRST_STEP")
    assert first.title.translation == "Первый шаг"
    assert first.desc.translation == "Пройдите обучающую главу."
    assert project.item_by_key("ACH_EMPTY_DESC").title.translation == "Молчаливый наблюдатель"
    assert project.item_by_key("ACH_NO_RUSSIAN_YET").title.translation == ""


def test_sal_full_language_table_with_russian_column(tmp_path, project):
    path = tmp_path / "sal_full.csv"
    rows = [
        ["icon", "key", "english", "german", "russian"],
        ["a.jpg", "ACH_FIRST_STEP", "First Step", "Der erste Schritt", "Первый шаг"],
        ["", "ACH_FIRST_STEP_opis", "Complete the tutorial chapter.", "Schließe das Tutorial-Kapitel ab.", "Пройдите обучающую главу."],
        ["b.jpg", "ACH_EMPTY_DESC", "", "", "Молчаливый наблюдатель"],
    ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows(rows)
    payload = load_csv(str(path), target_language="russian")
    assert payload.format == "csv-sal"
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 3
    first = project.item_by_key("ACH_FIRST_STEP")
    assert first.title.translation == "Первый шаг"
    assert first.desc.translation == "Пройдите обучающую главу."
    assert project.item_by_key("ACH_EMPTY_DESC").title.translation == "Молчаливый наблюдатель"


def test_csv_without_russian_column_reports_clear_error(tmp_path, project):
    path = tmp_path / "no_ru.csv"
    with open(path, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([["key", "english", "german"], ["ACH_FIRST_STEP", "First Step", "Erster Schritt"]])
    with pytest.raises(TranslationFormatError) as excinfo:
        project.import_file(str(path))
    assert "russian" in str(excinfo.value)


def test_csv_empty_or_invalid_files(tmp_path, project):
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(TranslationFormatError):
        load_csv(str(empty))
    garbage = tmp_path / "garbage.csv"
    garbage.write_bytes(b"\x00\x01\x02\x03binary")
    with pytest.raises(TranslationFormatError):
        load_csv(str(garbage), target_language="russian")
    with pytest.raises(TranslationFormatError):
        load_csv(str(tmp_path / "missing.csv"))


def test_csv_wide_third_party_aliases(tmp_path, project):
    path = tmp_path / "wide_alias.csv"
    rows = [
        ["Key", "Title", "Description"],
        ["ACH_FIRST_STEP", "Первый шаг", "Пройдите главу."],
        ["ACH_NO_RUSSIAN_YET", "", "Только описание"],
    ]
    with open(path, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows(rows)
    payload = load_csv(str(path), target_language="russian")
    assert payload.format == "csv-wide"
    report = project.import_file(str(path))
    assert report.ok
    assert report.applied == 3
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"
    assert project.item_by_key("ACH_FIRST_STEP").desc.translation == "Пройдите главу."
    assert project.item_by_key("ACH_NO_RUSSIAN_YET").title.translation == ""
    assert project.item_by_key("ACH_NO_RUSSIAN_YET").desc.translation == "Только описание"


# ======================================================================
# JSON / YAML
# ======================================================================
def test_json_roundtrip_and_shapes(tmp_path, demo_bytes, project):
    json_path = tmp_path / "project.json"
    export_document(project, str(json_path))
    fresh = _project(demo_bytes)
    report = fresh.import_file(str(json_path))
    assert report.ok, report.errors
    assert report.format == "json"
    assert report.applied == 0 and report.unchanged == 5 and report.skipped_empty == 11
    assert report.unknown == [] and report.conflicts == []

    # simple mapping
    simple = tmp_path / "simple.json"
    simple.write_text(
        json.dumps(
            {
                "app_id": "999001",
                "target_language": "russian",
                "ACH_FIRST_STEP": "Первый шаг",
                "ACH_EMPTY_DESC": {"title": "Молчаливый наблюдатель", "description": "Описание появилось"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fresh2 = _project(demo_bytes)
    rep2 = fresh2.import_file(str(simple))
    assert rep2.ok
    assert rep2.applied == 3
    assert fresh2.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"
    assert fresh2.item_by_key("ACH_EMPTY_DESC").desc.translation == "Описание появилось"

    # flat list of edits
    edits = tmp_path / "edits.json"
    edits.write_text(
        json.dumps(
            [
                {"key": "ACH_FIRST_STEP", "field": "title", "translation": "Из списка"},
                {"api_name": "ACH_EMPTY_DESC", "field": "description", "target": "Описание из списка"},
                {"key": "ACH_EMPTY_DESC", "field": "title", "translation": "Заголовок из списка", "original": "Silent Watcher"},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fresh3 = _project(demo_bytes)
    rep3 = fresh3.import_file(str(edits))
    assert rep3.ok and rep3.applied == 3
    assert fresh3.item_by_key("ACH_FIRST_STEP").title.translation == "Из списка"
    assert fresh3.item_by_key("ACH_EMPTY_DESC").desc.translation == "Описание из списка"

    # items as a mapping
    items_map = tmp_path / "items_map.json"
    items_map.write_text(
        json.dumps(
            {"items": {"ACH_FIRST_STEP": {"title": "Из словаря", "description": {"translation": "Описание из словаря"}}}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    fresh4 = _project(demo_bytes)
    rep4 = fresh4.import_file(str(items_map))
    assert rep4.ok and rep4.applied == 2
    assert fresh4.item_by_key("ACH_FIRST_STEP").title.translation == "Из словаря"
    assert fresh4.item_by_key("ACH_FIRST_STEP").desc.translation == "Описание из словаря"


def test_json_errors(tmp_path, project):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(TranslationFormatError):
        load_json(str(bad))
    empty = tmp_path / "empty.json"
    empty.write_text("{}", encoding="utf-8")
    with pytest.raises(TranslationFormatError):
        load_json(str(empty))
    weird = tmp_path / "weird.json"
    weird.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(TranslationFormatError):
        load_json(str(weird))


def test_yaml_roundtrip_and_simple_mapping(tmp_path, demo_bytes, project):
    yaml_path = tmp_path / "project.yaml"
    export_document(project, str(yaml_path))
    text = yaml_path.read_text(encoding="utf-8")
    assert "format: achlocievement-localization" in text
    assert "translation:" in text
    fresh = _project(demo_bytes)
    report = fresh.import_file(str(yaml_path))
    assert report.ok, report.errors
    assert report.format == "yaml"
    assert report.applied == 0 and report.unchanged == 5 and report.skipped_empty == 11

    simple = tmp_path / "simple.yml"
    simple.write_text(
        "ACH_FIRST_STEP: Первый шаг\nACH_EMPTY_DESC:\n  title: Молчаливый наблюдатель\n  description: Описание из YAML\n",
        encoding="utf-8",
    )
    fresh2 = _project(demo_bytes)
    rep2 = fresh2.import_file(str(simple))
    assert rep2.ok and rep2.applied == 3
    assert fresh2.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"
    assert fresh2.item_by_key("ACH_EMPTY_DESC").desc.translation == "Описание из YAML"
    bad = tmp_path / "bad.yaml"
    bad.write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(TranslationFormatError):
        load_yaml(str(bad))


def test_auto_format_detection_by_extension_and_content(tmp_path, project):
    csv_file = tmp_path / "data.csv"
    export_document(project, str(csv_file))
    payload = load_csv(str(csv_file), target_language="russian")
    assert payload.format == "csv-flat"
    noext = tmp_path / "noext"
    noext.write_bytes(csv_file.read_bytes())
    assert load_csv(str(noext), target_language="russian").format == "csv-flat"
