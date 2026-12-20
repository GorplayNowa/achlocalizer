"""Tests for the shared catalog (catalog v1): validation, builds, index, client, CLI."""

from __future__ import annotations

import base64
import json
import os

import pytest

from helpers import build_demo_schema
from achlocalizer.catalog import (
    CATALOG_FORMAT,
    TRANSLATION_FORMAT,
    CatalogClient,
    CatalogError,
    build_catalog_index,
    build_from_translation,
    load_translation_file,
    normalize_translation,
    translation_from_project,
    write_catalog_index,
    write_translation_file,
)
from achlocalizer.core.backup import sha256_bytes
from achlocalizer.core.kv import parse_kv_binary
from achlocalizer.core.schema import SteamSchema
from achlocalizer.localization.project import LocalizationProject


def make_translation(**overrides):
    data = {
        "format": TRANSLATION_FORMAT,
        "format_version": 2,
        "app_id": "999001",
        "game": "Clockwork Citadel (synthetic)",
        "language": "russian",
        "profile_id": "test-ru",
        "team": "Test Team",
        "source_language": "english",
        "version": "1.0.0",
        "updated_at": "2026-12-18T10:00:00Z",
        "authors": ["Tester"],
        "license": "CC-BY-4.0",
        "schema_sha256": [sha256_bytes(build_demo_schema())],
        "entries": {
            "ACH_FIRST_STEP": {"title": "Первый шаг", "description": "Описание первого шага."},
            "ACH_NO_RUSSIAN_YET": {"title": "Секрет"},
        },
    }
    data.update(overrides)
    return data


def make_project() -> LocalizationProject:
    raw = build_demo_schema()
    project = LocalizationProject.from_schema_bytes(raw, path="UserGameStatsSchema_999001.bin")
    for item in project.items:
        item.title.translation = ""
        if item.desc is not None:
            item.desc.translation = ""
    project.item_by_key("ACH_FIRST_STEP").title.translation = "Первый шаг"
    project.item_by_key("ACH_FIRST_STEP").desc.translation = "Описание первого шага."
    project.item_by_key("ACH_NO_RUSSIAN_YET").title.translation = "Секрет"
    return project


# ======================================================================
# validation and project -> translation
# ======================================================================
def test_normalize_translation_valid_and_canonical():
    normalized = normalize_translation(make_translation())
    assert normalized["format"] == TRANSLATION_FORMAT and normalized["format_version"] == 2
    assert normalized["app_id"] == "999001" and normalized["language"] == "russian"
    assert normalized["entries"]["ACH_FIRST_STEP"]["title"] == "Первый шаг"
    assert normalized["entries"]["ACH_NO_RUSSIAN_YET"] == {"title": "Секрет"}
    # empty fields are omitted, empty entries dropped
    data = make_translation(entries={"A": {"title": "  ", "description": ""}, "B": {"title": "Т", "description": ""}})
    normalized2 = normalize_translation(data)
    assert list(normalized2["entries"]) == ["B"] and "description" not in normalized2["entries"]["B"]
    # Russian language names are normalized to Steam codes
    assert normalize_translation(make_translation(language="russian"))["language"] == "russian"
    assert normalize_translation(make_translation(language="ru"))["language"] == "russian"


def test_normalize_translation_rejects_invalid_documents():
    with pytest.raises(CatalogError, match="JSON-объектом"):
        normalize_translation([])
    with pytest.raises(CatalogError, match="Неизвестный формат"):
        normalize_translation(make_translation(format="other"))
    with pytest.raises(CatalogError, match="версия"):
        normalize_translation(make_translation(format_version=1))
    with pytest.raises(CatalogError, match="App ID"):
        normalize_translation(make_translation(app_id="abc"))
    with pytest.raises(CatalogError, match="App ID перевода"):
        normalize_translation(make_translation(), expected_app_id="620")
    with pytest.raises(CatalogError, match="Язык перевода"):
        normalize_translation(make_translation(), expected_language="english")
    with pytest.raises(CatalogError, match="не должно быть пустым"):
        normalize_translation(make_translation(game=""))
    with pytest.raises(CatalogError, match="язык"):
        normalize_translation(make_translation(language="token"))
    with pytest.raises(CatalogError, match="SHA-256"):
        normalize_translation(make_translation(schema_sha256=["zzz"]))
    with pytest.raises(CatalogError, match="entries"):
        normalize_translation(make_translation(entries=[]))
    with pytest.raises(CatalogError, match="ни одной непустой"):
        normalize_translation(make_translation(entries={"A": {"title": "", "description": ""}}))
    with pytest.raises(CatalogError, match="title и description"):
        normalize_translation(make_translation(entries={"A": {"title": 1}}))
    with pytest.raises(CatalogError, match="NUL"):
        normalize_translation(make_translation(entries={"A": {"title": "a\x00b"}}))
    with pytest.raises(CatalogError, match="authors"):
        normalize_translation(make_translation(authors=[123]))
    # a single author string is accepted for convenience
    assert normalize_translation(make_translation(authors="Solo"))["authors"] == ["Solo"]


def test_translation_from_project_contains_only_translations():
    project = make_project()
    translation = translation_from_project(
        project, version="2.0.0", license="CC-BY-4.0", authors=["Author"], updated_at="2026-12-18T12:00:00Z"
    )
    assert translation["format"] == TRANSLATION_FORMAT
    assert translation["app_id"] == "999001" and translation["language"] == "russian"
    assert translation["game"] == "Clockwork Citadel (synthetic)" and translation["version"] == "2.0.0"
    assert translation["authors"] == ["Author"] and translation["license"] == "CC-BY-4.0"
    assert translation["schema_sha256"] == [project.schema_sha256]
    assert translation["entries"]["ACH_FIRST_STEP"] == {
        "title": "Первый шаг",
        "description": "Описание первого шага.",
    }
    assert translation["entries"]["ACH_NO_RUSSIAN_YET"] == {"title": "Секрет"}
    assert "ACH_EMPTY_DESC" not in translation["entries"]  # empty translation is omitted
    assert "ACH_ALCHEMIST" not in translation["entries"]  # was cleared in make_project
    # no original English text is stored anywhere in the translation file
    dumped = json.dumps(translation, ensure_ascii=False)
    assert "First Step" not in dumped and "Complete the tutorial chapter." not in dumped
    assert "Beyond the Clockwork Gate" not in dumped


# ======================================================================
# build from translation
# ======================================================================
def test_build_from_translation_applies_strings_and_is_lossless():
    raw = build_demo_schema()
    result = build_from_translation(make_translation(), raw)
    assert result.ok and result.data is not None, result.errors
    schema = SteamSchema(parse_kv_binary(result.data))
    ach = schema.find_item("ACH_FIRST_STEP")
    assert ach.title.existing_text("russian") == "Первый шаг"
    assert ach.desc.existing_text("russian") == "Описание первого шага."
    assert schema.find_item("ACH_NO_RUSSIAN_YET").title.existing_text("russian") == "Секрет"
    # untranslated items keep original bytes / English text
    assert schema.find_item("ACH_EMPTY_DESC").title.existing_text("russian") is None
    # original untouched
    assert SteamSchema(parse_kv_binary(raw)).find_item("ACH_FIRST_STEP").title.existing_text("russian") is None


def test_build_from_translation_rejects_foreign_app_id_and_warns_unknown_keys():
    raw = build_demo_schema()
    foreign = make_translation(app_id="620")
    result = build_from_translation(foreign, raw)
    assert result.ok is False and result.data is None
    assert any("App ID" in e for e in result.errors)

    unknown = make_translation(entries={"NO_SUCH_ACH": {"title": "Нет"}})
    result2 = build_from_translation(unknown, raw)
    assert result2.ok is True and result2.data is not None
    assert result2.unknown_keys == ["NO_SUCH_ACH"]
    assert any("NO_SUCH_ACH" in w for w in result2.warnings)
    assert result2.data == raw  # nothing applicable => identical bytes


def test_load_and_write_translation_file_roundtrip(tmp_path):
    path = tmp_path / "catalog" / "games" / "999001" / "russian.json"
    translation = normalize_translation(make_translation())
    write_translation_file(str(path), translation)
    assert path.is_file()
    loaded = load_translation_file(str(path))
    assert loaded == translation
    with pytest.raises(CatalogError, match="не является корректным JSON"):
        bad = tmp_path / "bad.json"
        bad.write_text("{", encoding="utf-8")
        load_translation_file(str(bad))
    with pytest.raises(CatalogError, match="Не удалось прочитать"):
        load_translation_file(str(tmp_path / "missing.json"))


# ======================================================================
# index generation
# ======================================================================
def _write_catalog(root, *translations):
    for translation in translations:
        profile_id = translation["profile_id"]
        team_dir = os.path.join(root, "teams", profile_id)
        profile_path = os.path.join(team_dir, "profile.json")
        if not os.path.exists(profile_path):
            os.makedirs(team_dir, exist_ok=True)
            profile = {
                "format": "achlocalizer-profile", "format_version": 1,
                "id": profile_id, "team": translation["team"], "language": translation["language"],
                "created_at": translation.get("updated_at") or "2026-12-18T00:00:00Z",
                "description": "", "license": translation.get("license", ""),
                "rules_url": "", "glossary_url": "",
            }
            with open(profile_path, "w", encoding="utf-8") as fh:
                json.dump(profile, fh, ensure_ascii=False, indent=2)
        path = os.path.join(team_dir, "games", f"{translation['app_id']}.json")
        write_translation_file(path, translation)
    return root


def test_build_catalog_index_and_errors(tmp_path):
    root = _write_catalog(
        str(tmp_path / "catalog"),
        normalize_translation(make_translation()),
        normalize_translation(
            make_translation(app_id="620", game="Portal 2", language="english", profile_id="test-en", team="Test EN", entries={"ACH_A": {"title": "A"}})
        ),
    )
    index_path = os.path.join(root, "index.json")
    index = write_catalog_index(root, output_path=index_path, base_url="https://example.test/catalog/v1/", generated_at="2026-12-18T00:00:00Z")
    assert index["format"] == CATALOG_FORMAT and index["format_version"] == 2
    assert index["generated_at"] == "2026-12-18T00:00:00Z"
    assert index["base_url"] == "https://example.test/catalog/v1/"
    assert len(index["entries"]) == 2
    first = index["entries"][0]
    assert first["app_id"] == "620" and first["language"] == "english" and first["path"] == "teams/test-en/games/620.json"
    assert first["achievements"] == 1 and first["fields"] == 1
    raw = open(os.path.join(root, first["path"]), "rb").read()
    assert first["sha256"] == sha256_bytes(raw) and first["size"] == len(raw)
    second = index["entries"][1]
    assert second["app_id"] == "999001" and second["achievements"] == 2 and second["fields"] == 3
    assert json.loads(open(index_path, encoding="utf-8").read())["entries"] == index["entries"]

    # Invalid file -> CatalogError naming the file
    bad_root = str(tmp_path / "bad_catalog")
    bad_path = os.path.join(bad_root, "teams", "test-ru", "games", "620.json")
    os.makedirs(os.path.dirname(bad_path), exist_ok=True)
    json.dump({"format": "achlocalizer-profile", "format_version": 1, "id": "test-ru", "team": "Test Team", "language": "russian", "created_at": "2026-12-18T00:00:00Z"}, open(os.path.join(bad_root, "teams", "test-ru", "profile.json"), "w", encoding="utf-8"))
    os.makedirs(os.path.dirname(bad_path), exist_ok=True)
    with open(bad_path, "w", encoding="utf-8") as fh:
        json.dump({"format": "nope"}, fh)
    with pytest.raises(CatalogError, match="620.json"):
        build_catalog_index(bad_root)
    with pytest.raises(CatalogError, match="не найдена"):
        build_catalog_index(str(tmp_path / "missing"))
    # app id mismatch with folder / filename
    wrong_root = str(tmp_path / "wrong")
    wrong_path = os.path.join(wrong_root, "teams", "test-ru", "games", "620.json")
    os.makedirs(os.path.join(wrong_root, "teams", "test-ru"), exist_ok=True)
    json.dump({"format": "achlocalizer-profile", "format_version": 1, "id": "test-ru", "team": "Test Team", "language": "russian", "created_at": "2026-12-18T00:00:00Z"}, open(os.path.join(wrong_root, "teams", "test-ru", "profile.json"), "w", encoding="utf-8"))
    os.makedirs(os.path.dirname(wrong_path), exist_ok=True)
    json.dump(make_translation(app_id="999001", language="russian"), open(wrong_path, "w", encoding="utf-8"), ensure_ascii=False)
    with pytest.raises(CatalogError, match="не совпадает"):
        build_catalog_index(wrong_root)


# ======================================================================
# CatalogClient (fake fetcher, caching, checksums)
# ======================================================================
def build_fake_catalog(tmp_path):
    root = _write_catalog(str(tmp_path / "catalog"), normalize_translation(make_translation()))
    index = write_catalog_index(root, output_path=os.path.join(root, "index.json"), generated_at="2026-12-18T00:00:00Z")
    files = {
        "https://example.test/catalog/v2/index.json": open(os.path.join(root, "index.json"), "rb").read(),
        "https://example.test/catalog/v2/teams/test-ru/games/999001.json": open(
            os.path.join(root, "teams", "test-ru", "games", "999001.json"), "rb"
        ).read(),
    }
    return index, files


def test_catalog_client_fetch_find_translation_and_cache(tmp_path):
    _index, files = build_fake_catalog(tmp_path)
    calls = []

    def fetcher(url):
        calls.append(url)
        if url not in files:
            raise CatalogError(f"404: {url}")
        return files[url]

    client = CatalogClient(
        "https://example.test/catalog/v2/index.json", cache_dir=str(tmp_path / "cache"), fetcher=fetcher
    )
    entries = client.find("999001", language="russian")
    assert len(entries) == 1 and entries[0]["language"] == "russian" and calls == ["https://example.test/catalog/v2/index.json"]
    # index cached: second call doesn't hit network
    assert client.index()["entries"] == client.index()["entries"] and len(calls) == 1
    translation = client.get_translation(entries[0])
    assert translation["entries"]["ACH_FIRST_STEP"]["title"] == "Первый шаг"
    assert calls[-1].endswith("/teams/test-ru/games/999001.json")
    # translation cached by sha256
    assert client.get_translation(entries[0])["app_id"] == "999001" and len(calls) == 2
    # find another language / unknown app
    assert client.find("999001", language="english") == []
    assert client.find("620") == []
    assert client.translation_url(entries[0]).endswith("/teams/test-ru/games/999001.json")


def test_catalog_client_checks_checksum_and_falls_back_to_cache(tmp_path):
    _index, files = build_fake_catalog(tmp_path)
    state = {"fail": False, "corrupt": False}
    calls = []

    def fetcher(url):
        calls.append(url)
        if state["fail"]:
            raise CatalogError("network down")
        if state["corrupt"] and url.endswith("999001.json"):
            return b'{"format":"broken"}'
        return files[url]

    client = CatalogClient(
        "https://example.test/catalog/v2/index.json", cache_dir=str(tmp_path / "cache"), fetcher=fetcher
    )
    entry = client.find("999001")[0]
    client.get_translation(entry)
    # corrupt download for a fresh cache: rejected by sha256
    state["corrupt"] = True
    other_cache = CatalogClient(
        "https://example.test/catalog/v2/index.json",
        cache_dir=str(tmp_path / "cache2"),
        fetcher=lambda url: files[url] if url.endswith("index.json") else b"broken",
    )
    with pytest.raises(CatalogError, match="SHA-256"):
        other_cache.get_translation(entry)
    # network down: cached index and translation still work
    state["fail"] = True
    assert client.find("999001")[0]["path"] == "teams/test-ru/games/999001.json"
    assert client.get_translation(entry)["app_id"] == "999001"
    # network down with empty cache: clear error
    offline = CatalogClient(
        "https://example.test/catalog/v2/index.json",
        cache_dir=str(tmp_path / "empty"),
        fetcher=lambda url: (_ for _ in ()).throw(CatalogError("network down")),
    )
    with pytest.raises(CatalogError, match="Каталог недоступен"):
        offline.index(refresh=True)
    # wrong sha in index -> cache rejected and fresh download rejected
    state["fail"] = False
    bad_entry = dict(entry, sha256="0" * 64)
    with pytest.raises(CatalogError, match="SHA-256"):
        client.get_translation(bad_entry, refresh=True)


# ======================================================================
# CLI catalog commands
# ======================================================================
def test_cli_catalog_bundle_and_index(tmp_path, capsys):
    from achlocalizer.cli.main import main as cli_main

    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(build_demo_schema())
    project_path = tmp_path / "project.json"
    assert cli_main(["extract", str(schema_path), "-o", str(project_path), "--json"]) == 0
    capsys.readouterr()
    project = LocalizationProject.load(str(project_path))
    for item in project.items:
        item.title.translation = ""
        if item.desc is not None:
            item.desc.translation = ""
    project.item_by_key("ACH_FIRST_STEP").title.translation = "Первый шаг"
    project.item_by_key("ACH_FIRST_STEP").desc.translation = "Описание первого шага."
    project.save(str(project_path))

    catalog_root = tmp_path / "catalog"
    code = cli_main(
        [
            "catalog-bundle", str(project_path), "--out", str(catalog_root), "--version", "1.0.0",
            "--license", "CC-BY-4.0", "--author", "Tester", "--updated-at", "2026-12-18T10:00:00Z", "--json",
        ]
    )
    out = capsys.readouterr().out
    data = json.loads(out)
    assert code == 0 and data["ok"] is True and data["app_id"] == "999001"
    bundle_path = os.path.join(str(catalog_root), "teams", "default", "games", "999001.json")
    assert data["path"] == bundle_path and os.path.isfile(bundle_path)
    assert data["achievements"] == 1 and data["fields"] == 2
    translation = load_translation_file(bundle_path)
    assert translation["entries"] == {"ACH_FIRST_STEP": {"title": "Первый шаг", "description": "Описание первого шага."}}
    assert translation["authors"] == ["Tester"] and translation["license"] == "CC-BY-4.0"

    code, data = _run_cli_json(cli_main, ["catalog-index", str(catalog_root), "--base-url", "https://example.test/v2/"], capsys)
    assert code == 0 and data["ok"] is True and data["entries"] == 1
    index_path = os.path.join(str(catalog_root), "index.json")
    index = json.loads(open(index_path, encoding="utf-8").read())
    assert index["entries"][0]["sha256"] == data["index"]["entries"][0]["sha256"]
    assert index["base_url"] == "https://example.test/v2/"


def _run_cli_json(cli_main, args, capsys):
    code = cli_main(list(args) + ["--json"])
    out, err = capsys.readouterr()
    try:
        return code, json.loads(out)
    except json.JSONDecodeError as exc:  # pragma: no cover
        raise AssertionError(f"not JSON: {out!r} / {err!r}") from exc


def test_cli_catalog_install_local_file_quiet_and_build_only(tmp_path, monkeypatch, capsys):
    from achlocalizer.cli.main import main as cli_main
    from achlocalizer.steam import autoinstall

    raw = build_demo_schema()
    steam = tmp_path / "Steam"
    stats = steam / "appcache" / "stats"
    stats.mkdir(parents=True)
    target = stats / "UserGameStatsSchema_999001.bin"
    target.write_bytes(raw)
    translation_path = tmp_path / "russian.json"
    write_translation_file(str(translation_path), make_translation())

    # build only (-o): original is not modified
    out_bin = tmp_path / "out.bin"
    code, data = _run_cli_json(
        cli_main,
        ["catalog-install", "--translation-file", str(translation_path), "--original", str(target), "-o", str(out_bin)],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["output"] == str(out_bin)
    assert out_bin.read_bytes() != raw and target.read_bytes() == raw
    schema = SteamSchema(parse_kv_binary(out_bin.read_bytes()))
    assert schema.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг"
    # writing over the original is refused
    code, data = _run_cli_json(
        cli_main,
        ["catalog-install", "--translation-file", str(translation_path), "--original", str(target), "-o", str(target)],
        capsys,
    )
    assert code == 1 and data["ok"] is False

    # quiet install (installer mode): no output on success, file installed, registered in guard
    monkeypatch.setattr(autoinstall, "is_steam_running", lambda: False)
    monkeypatch.setenv("ACHLOC_INSTALLED_DIR", str(tmp_path / "installed"))
    monkeypatch.setenv("ACHLOC_GUARD_LOG", str(tmp_path / "guard.log"))
    code = cli_main(
        [
            "catalog-install", "--translation-file", str(translation_path), "--original", str(target),
            "--no-relaunch", "--quiet",
        ]
    )
    out, err = capsys.readouterr()
    assert code == 0 and out == "" and err == ""
    schema2 = SteamSchema(parse_kv_binary(target.read_bytes()))
    assert schema2.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг"
    from achlocalizer.steam.guard import list_installed

    entries = list_installed()
    assert len(entries) == 1 and entries[0].app_id == "999001"

    # app id mismatch in --translation-file
    code, data = _run_cli_json(
        cli_main,
        ["catalog-install", "620", "--translation-file", str(translation_path), "--original", str(target), "-o", str(out_bin)],
        capsys,
    )
    assert code == 1 and data["ok"] is False


def test_cli_catalog_install_from_file_url_catalog(tmp_path, monkeypatch, capsys):
    from achlocalizer.cli.main import main as cli_main
    from achlocalizer.steam import autoinstall

    catalog_root = _write_catalog(str(tmp_path / "catalog"), normalize_translation(make_translation()))
    index_path = os.path.join(catalog_root, "index.json")
    write_catalog_index(catalog_root, output_path=index_path)
    index_url = "file:///" + index_path.replace("\\", "/")

    raw = build_demo_schema()
    target = tmp_path / "UserGameStatsSchema_999001.bin"
    target.write_bytes(raw)
    out_bin = tmp_path / "built.bin"
    cache_dir = tmp_path / "cache"
    code, data = _run_cli_json(
        cli_main,
        [
            "catalog-install", "999001", "--lang", "russian", "--catalog-url", index_url,
            "--cache-dir", str(cache_dir), "--original", str(target), "-o", str(out_bin),
        ],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["translation"]["app_id"] == "999001"
    assert data["translation"]["language"] == "russian"
    assert out_bin.read_bytes() != raw
    assert any(p.suffix == ".json" for p in cache_dir.rglob("*"))
    # unknown app id
    code, data = _run_cli_json(
        cli_main,
        ["catalog-install", "620", "--catalog-url", index_url, "--cache-dir", str(cache_dir), "--original", str(target), "-o", str(out_bin)],
        capsys,
    )
    assert code == 1 and data["ok"] is False


def test_cli_catalog_sync_installs_all_and_dry_run(tmp_path, monkeypatch, capsys):
    import importlib

    cli_module = importlib.import_module("achlocalizer.cli.main")
    from achlocalizer.steam.guard import list_installed

    # fake catalog with our synthetic 999001 translation
    catalog_root = _write_catalog(str(tmp_path / "catalog"), normalize_translation(make_translation()))
    index_path = os.path.join(catalog_root, "index.json")
    write_catalog_index(catalog_root, output_path=index_path)
    index_url = "file:///" + index_path.replace("\\", "/")

    raw = build_demo_schema()
    target = tmp_path / "Steam" / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"
    target.parent.mkdir(parents=True)
    target.write_bytes(raw)

    monkeypatch.setattr(cli_module, "_make_discovery", lambda steam: None)
    monkeypatch.setattr(cli_module, "resolve_schema_path", lambda spec, discovery=None: str(target))
    monkeypatch.setattr(cli_module, "is_steam_running", lambda: False)
    monkeypatch.setenv("ACHLOC_LOCALIZER_INSTALLED_DIR", str(tmp_path / "installed"))

    # dry run does not modify the schema
    code, data = _run_cli_json(
        cli_module.main,
        ["catalog-sync", "--catalog-url", index_url, "--cache-dir", str(tmp_path / "cache"), "--dry-run", "--app-ids", "999001"],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["dry_run"] is True, data
    assert data["results"][0]["status"] == "would_install"
    assert target.read_bytes() == raw
    assert data["registered"] == []

    # real sync with --no-relaunch: installs and registers in the guard
    code, data = _run_cli_json(
        cli_module.main,
        ["catalog-sync", "--catalog-url", index_url, "--cache-dir", str(tmp_path / "cache"), "--no-relaunch", "--app-ids", "999001"],
        capsys,
    )
    assert code == 0 and data["ok"] is True, data
    assert data["results"][0]["status"] == "installed" and data["results"][0]["ok"] is True
    assert data["results"][0]["backup_id"]
    schema = SteamSchema(parse_kv_binary(target.read_bytes()))
    assert schema.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг"
    assert len(list_installed()) == 1 and list_installed()[0].app_id == "999001"

    # second sync: already installed, no new install / backup
    before_bytes = target.read_bytes()
    backups_before = len([p for p in (tmp_path / "backups").rglob("*") if p.is_file()]) if (tmp_path / "backups").exists() else 0
    code, data = _run_cli_json(
        cli_module.main,
        ["catalog-sync", "--catalog-url", index_url, "--cache-dir", str(tmp_path / "cache"), "--no-relaunch", "--backup-dir", str(tmp_path / "backups"), "--app-ids", "999001"],
        capsys,
    )
    assert code == 0 and data["results"][0]["status"] == "already_installed"
    assert target.read_bytes() == before_bytes

    # missing schema is reported as skipped warning, not a hard error
    def missing(spec, discovery=None):
        raise FileNotFoundError("no schema for " + str(spec))

    monkeypatch.setattr(cli_module, "resolve_schema_path", missing)
    code, data = _run_cli_json(
        cli_module.main,
        ["catalog-sync", "--catalog-url", index_url, "--cache-dir", str(tmp_path / "cache"), "--dry-run", "--app-ids", "999001"],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["results"][0]["status"] == "skipped"
    assert any("no schema" in w for w in data["warnings"])


def test_catalog_moderation_rejects_spoofing_markup_and_scripts():
    with pytest.raises(CatalogError, match="управляющий символ"):
        normalize_translation(make_translation(entries={"A": {"title": "bad\x07text"}}))
    with pytest.raises(CatalogError, match="невидимый"):
        normalize_translation(make_translation(entries={"A": {"title": "abc\u202edef"}}))
    with pytest.raises(CatalogError, match="HTML"):
        normalize_translation(make_translation(entries={"A": {"description": "click <script>alert(1)</script>"}}))
    with pytest.raises(CatalogError, match="опасную ссылку"):
        normalize_translation(make_translation(entries={"A": {"description": "javascript:alert(1)"}}))
    with pytest.raises(CatalogError, match="слишком длинное"):
        normalize_translation(make_translation(entries={"A": {"title": "x" * 1025}}))
    with pytest.raises(CatalogError, match="слишком длинное"):
        normalize_translation(make_translation(entries={"A": {"description": "x" * 8193}}))
    # harmless angle brackets / unicode / newlines are still allowed
    ok = normalize_translation(make_translation(entries={"A": {"title": "1 < 2", "description": "строка\nвторая"}}))
    assert ok["entries"]["A"]["title"] == "1 < 2"


def test_catalog_client_verifies_ed25519_signature(tmp_path):
    from achlocalizer.core.ed25519 import public_key, sign
    from achlocalizer.catalog import verify_index_signature

    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    pub = public_key(seed)
    catalog_root = _write_catalog(str(tmp_path / "catalog"), normalize_translation(make_translation()))
    index = write_catalog_index(catalog_root, output_path=os.path.join(catalog_root, "index.json"), generated_at="2026-12-18T00:00:00Z")
    index_bytes = open(os.path.join(catalog_root, "index.json"), "rb").read()
    signature = base64.b64encode(sign(seed, index_bytes)).decode("ascii") + "\n"
    assert verify_index_signature(index_bytes, signature, pub.hex()) is True
    assert verify_index_signature(index_bytes + b" ", signature, pub.hex()) is False

    translation_bytes = open(os.path.join(catalog_root, "teams", "test-ru", "games", "999001.json"), "rb").read()
    files = {
        "https://signed.test/v2/index.json": index_bytes,
        "https://signed.test/v2/index.json.sig": signature.encode("ascii"),
        "https://signed.test/v2/teams/test-ru/games/999001.json": translation_bytes,
    }
    client = CatalogClient(
        "https://signed.test/v2/index.json", cache_dir=str(tmp_path / "cache"), fetcher=lambda url: files[url],
        require_signature=True, public_key_hex=pub.hex(),
    )
    entry = client.find("999001", language="russian")[0]
    assert client.get_translation(entry)["entries"]["ACH_FIRST_STEP"]["title"] == "Первый шаг"

    # tampered index with the old signature is rejected
    tampered = dict(files)
    tampered["https://signed.test/v2/index.json"] = index_bytes.replace(b'"game": "Clockwork Citadel (synthetic)"', b'"game": "Evil"')
    bad = CatalogClient(
        "https://signed.test/v2/index.json", cache_dir=str(tmp_path / "cache2"), fetcher=lambda url: tampered[url],
        require_signature=True, public_key_hex=pub.hex(),
    )
    with pytest.raises(CatalogError, match="Подпись каталога"):
        bad.index()

    # missing signature is rejected when required
    no_sig = CatalogClient(
        "https://signed.test/v2/index.json", cache_dir=str(tmp_path / "cache3"),
        fetcher=lambda url: files[url] if not url.endswith(".sig") else (_ for _ in ()).throw(CatalogError("404")),
        require_signature=True, public_key_hex=pub.hex(),
    )
    with pytest.raises(CatalogError, match="не подписан"):
        no_sig.index()
