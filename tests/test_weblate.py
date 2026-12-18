"""Tests for the Weblate adapter (Gettext PO with stable msgctxt IDs) and API helper."""

from __future__ import annotations

import json
import os
import urllib.error

import pytest

from helpers import build_demo_schema
from achlocalizer.core.schema import SteamSchema
from achlocalizer.core.kv import parse_kv_binary
from achlocalizer.formats.pofmt import (
    export_po_file,
    field_stable_id,
    import_po_file,
    language_for_weblate_code,
    parse_po,
    project_to_po,
    weblate_code_for_language,
)
from achlocalizer.formats.weblate_api import WeblateError, weblate_pull, weblate_push
from achlocalizer.localization.project import LocalizationProject


def make_project(target_language: str = "russian") -> LocalizationProject:
    raw = build_demo_schema()
    project = LocalizationProject.from_schema_bytes(raw, path="UserGameStatsSchema_999001.bin", target_language=target_language)
    first = project.item_by_key("ACH_FIRST_STEP")
    first.title.translation = "Первый шаг"
    first.desc.translation = "Описание первого шага."
    return project


def test_weblate_language_code_mapping():
    assert weblate_code_for_language("russian") == "ru"
    assert weblate_code_for_language("ukrainian") == "uk"
    assert weblate_code_for_language("german") == "de"
    assert weblate_code_for_language("brazilian") == "pt-br"
    assert weblate_code_for_language("koreana") == "ko"
    assert language_for_weblate_code("ru") == "russian"
    assert language_for_weblate_code("ru_RU") == "russian"
    assert language_for_weblate_code("uk") == "ukrainian"
    assert language_for_weblate_code("de-AT") == "german"
    assert language_for_weblate_code("pt_BR") == "brazilian"
    assert language_for_weblate_code("zh_CN") == "schinese"
    assert language_for_weblate_code("zh_TW") == "tchinese"


def test_po_export_stable_ids_context_and_unicode():
    project = make_project()
    text, stats = project_to_po(project)
    assert stats["entries"] >= 14 and stats["app_id"] == "999001"
    assert stats["weblate_language"] == "ru" and stats["target_language"] == "russian"
    assert "X-AchLocalizer-App-ID: 999001" in text
    assert "Language: ru" in text
    assert 'msgctxt "achievement/ACH_FIRST_STEP/title"' in text
    assert 'msgid "First Step"' in text
    assert 'msgstr "Первый шаг"' in text
    assert 'msgctxt "achievement/ACH_FIRST_STEP/description"' in text
    # group stable id: group/<id>/title
    group_item = project.groups[0]
    group_id = group_item.internal_id.split("/", 1)[1]
    assert field_stable_id(group_item, "title") == f"group/{group_id}/title"
    assert f'msgctxt "group/{group_id}/title"' in text
    # unicode/special chars survive PO escaping (ё, quotes, em dash)
    assert "«Утро» алхимика — Ёж и Ко" in text
    # Russian is not forced: German/Ukrainian projects export their own Weblate code
    de_text, de_stats = project_to_po(make_project("german"), weblate_language="de")
    assert de_stats["weblate_language"] == "de" and "Language: de" in de_text
    uk_text, uk_stats = project_to_po(make_project("ukrainian"))
    assert uk_stats["weblate_language"] == "uk"


def test_po_roundtrip_import_reordered_partial_and_safe_merge(tmp_path):
    project = make_project()
    po_text, _stats = project_to_po(project)
    header, entries = parse_po(po_text)
    assert len(entries) > 10
    # simulate Weblate: reorder entries, translate ACH_ALCHEMIST (German? no, target project is russian),
    # add an unknown ID, leave some translations empty, change one msgid to test mismatch reporting
    by_id = {e.msgctxt: e for e in entries}
    by_id["achievement/ACH_ALCHEMIST/title"].msgstr = "Новый алхимик"
    by_id["achievement/ACH_NO_RUSSIAN_YET/title"].msgstr = "За воротами"
    # empty msgstr must not erase existing translation
    by_id["achievement/ACH_FIRST_STEP/title"].msgstr = ""
    # stale source text mismatch should be reported but translation applied by stable ID
    by_id["achievement/ACH_EMPTY_DESC/title"].msgid = "Old source text"
    by_id["achievement/ACH_EMPTY_DESC/title"].msgstr = "Молчаливый наблюдатель"
    from achlocalizer.formats.pofmt import PoEntry
    by_id["achievement/UNKNOWN_ACH/title"] = PoEntry(msgctxt="achievement/UNKNOWN_ACH/title", msgid="X", msgstr="Y")
    entries.append(by_id["achievement/UNKNOWN_ACH/title"])

    # rebuild PO in reversed order
    lines = [po_text.split("\n\n")[0]]
    for entry in reversed(entries):
        lines.append("")
        lines.append(f'#. context: {entry.msgctxt}')
        lines.append(f'msgctxt "{entry.msgctxt}"')
        # escape like writer (simple entries have no quotes in these test fields)
        lines.append(f'msgid "{entry.msgid.replace(chr(34), chr(92)+chr(34))}"')
        lines.append(f'msgstr "{entry.msgstr.replace(chr(34), chr(92)+chr(34))}"')
    reordered = "\n".join(lines) + "\n"

    report = import_po_file(project, _write(tmp_path / "reordered.po", reordered))
    assert report.ok is True, report.errors
    assert report.applied >= 3
    assert any(item["id"] == "achievement/ACH_ALCHEMIST/title" for item in report.applied_items)
    assert any(item["id"] == "achievement/ACH_NO_RUSSIAN_YET/title" for item in report.applied_items)
    assert any(u["id"] == "achievement/UNKNOWN_ACH/title" for u in report.unknown)
    assert any(m["id"] == "achievement/ACH_EMPTY_DESC/title" for m in report.original_mismatches)
    # reordered/partial import didn't erase or clear existing translations
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"
    assert project.item_by_key("ACH_FIRST_STEP").desc.translation == "Описание первого шага."
    assert project.item_by_key("ACH_ALCHEMIST").title.translation == "Новый алхимик"
    assert project.item_by_key("ACH_NO_RUSSIAN_YET").title.translation == "За воротами"
    assert project.item_by_key("ACH_EMPTY_DESC").title.translation == "Молчаливый наблюдатель"
    # untouched fields still have their old translations
    assert project.item_by_key("ACH_LONG_TEXT").title.translation == "Вся история целиком"

    # second import with only one translated entry: other existing translations remain
    partial = "\n".join(
        [
            'msgid ""',
            'msgstr ""',
            '"Language: ru\\n"',
            '"X-AchLocalizer-App-ID: 999001\\n"',
            "",
            'msgctxt "achievement/ACH_FIRST_STEP/description"',
            'msgid "Complete the tutorial chapter."',
            'msgstr "Новое описание шага."',
            "",
        ]
    )
    report2 = import_po_file(project, _write(tmp_path / "partial.po", partial))
    assert report2.ok is True and report2.applied == 1
    assert project.item_by_key("ACH_FIRST_STEP").desc.translation == "Новое описание шага."
    assert project.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг"
    assert project.item_by_key("ACH_NO_RUSSIAN_YET").title.translation == "За воротами"
    # building from the merged project still works losslessly and contains the new strings
    built = project.build(build_demo_schema())
    assert built.ok and built.data
    schema = SteamSchema(parse_kv_binary(built.data))
    assert schema.find_item("ACH_FIRST_STEP").desc.existing_text("russian") == "Новое описание шага."
    assert schema.find_item("ACH_NO_RUSSIAN_YET").title.existing_text("russian") == "За воротами"


def _write(path, text: str):
    path.write_text(text, encoding="utf-8", newline="\n")
    return str(path)


def test_po_import_rejects_wrong_app_id_and_language(tmp_path):
    project = make_project()
    po_text, _ = project_to_po(project)
    wrong_app = po_text.replace("X-AchLocalizer-App-ID: 999001", "X-AchLocalizer-App-ID: 620")
    report = import_po_file(project, _write(tmp_path / "wrong_app.po", wrong_app))
    assert report.ok is False and any("App ID" in e for e in report.errors)
    wrong_lang = po_text.replace("Language: ru", "Language: de")
    report2 = import_po_file(project, _write(tmp_path / "wrong_lang.po", wrong_lang))
    assert report2.ok is False and any("Язык PO" in e for e in report2.errors)
    report3 = import_po_file(project, _write(tmp_path / "wrong_lang2.po", wrong_lang), force_language=True)
    assert report3.ok is True


def test_group_translation_roundtrip_through_po(tmp_path):
    project = make_project()
    group_item = project.groups[0]
    group_id = group_item.internal_id.split("/", 1)[1]
    po_text, _ = project_to_po(project)
    po_text = po_text.replace(f'msgctxt "group/{group_id}/title"\nmsgid "', f'msgctxt "group/{group_id}/title"\nmsgid "', 1)
    # replace the group msgstr (empty) with a translation
    import re
    pattern = re.compile(r'(msgctxt "group/' + re.escape(group_id) + r'/title"\nmsgid "(?:[^"\\]|\\.)*"\n)msgstr "(?:[^"\\]|\\.)*"')
    po_text, count = pattern.subn(r'\1msgstr "Основы (перевод)"', po_text)
    assert count == 1
    report = import_po_file(project, _write(tmp_path / "group.po", po_text))
    assert report.ok is True
    assert group_item.title.translation == "Основы (перевод)"
    built = project.build(build_demo_schema())
    assert built.ok and built.data
    schema = SteamSchema(parse_kv_binary(built.data))
    assert schema.groups[0].title.existing_text("russian") == "Основы (перевод)"


def test_cli_weblate_export_import(tmp_path, capsys):
    from achlocalizer.cli.main import main as cli_main

    project = make_project()
    project_path = tmp_path / "project.json"
    project.save(str(project_path))
    po_path = tmp_path / "ru.po"
    code = cli_main(["weblate-export", str(project_path), "-o", str(po_path), "--json"])
    out, _ = capsys.readouterr()
    data = json.loads(out)
    assert code == 0 and data["ok"] is True and data["weblate_language"] == "ru" and po_path.is_file()
    content = po_path.read_text(encoding="utf-8").replace('msgstr "Первый шаг"', 'msgstr "Шаг первый"')
    po_path.write_text(content, encoding="utf-8", newline="\n")
    code = cli_main(["weblate-import", str(project_path), str(po_path), "--json"])
    out, _ = capsys.readouterr()
    data = json.loads(out)
    assert code == 0 and data["ok"] is True and data["report"]["applied"] >= 1
    loaded = LocalizationProject.load(str(project_path))
    assert loaded.item_by_key("ACH_FIRST_STEP").title.translation == "Шаг первый"


class _FakeResponse:
    def __init__(self, data: bytes, status: int = 200):
        self._data = data
        self.status = status

    def read(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_weblate_api_pull_and_push_with_mocked_http(monkeypatch):
    import achlocalizer.formats.weblate_api as api

    calls = []

    def fake_urlopen(req, timeout=30):
        calls.append(req)
        if req.method == "GET":
            return _FakeResponse(b'msgid ""\nmsgstr ""\n"Language: ru\\n"\n')
        return _FakeResponse(b'{"result": "ok"}', status=200)

    monkeypatch.setattr(api.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("WEBLATE_TOKEN", "secret-token-value")
    text = weblate_pull("https://weblate.example/", "proj", "ach", "ru")
    assert "Language: ru" in text
    req = calls[0]
    assert req.full_url == "https://weblate.example/api/translations/proj/ach/ru/file/"
    assert req.get_header("Authorization") == "Token secret-token-value"
    result = weblate_push("https://weblate.example", "proj", "ach", "ru", text, filename="ru.po", method="translate")
    assert result["status"] == 200 and result["response"] == {"result": "ok"}
    req2 = calls[1]
    assert req2.method == "POST" and req2.full_url.endswith("/api/translations/proj/ach/ru/file/")
    assert b'name="method"\r\n\r\ntranslate' in req2.data
    assert b"Language: ru" in req2.data and b'filename="ru.po"' in req2.data
    # missing token is a clear error, no token is printed
    monkeypatch.delenv("WEBLATE_TOKEN", raising=False)
    with pytest.raises(WeblateError, match="WEBLATE_TOKEN"):
        weblate_pull("https://weblate.example", "proj", "ach", "ru")
    with pytest.raises(WeblateError, match="метод"):
        weblate_push("https://weblate.example", "proj", "ach", "ru", text, token="x", method="bad")
