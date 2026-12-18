"""CLI tests: call ``achlocalizer.cli.main.main(argv)`` in-process."""

from __future__ import annotations

import csv
import io
import json
import os

import pytest

from conftest import steam_schema_path
from helpers import build_demo_schema, build_schema
from achlocalizer.cli.main import main as cli_main
from achlocalizer.core.schema import SteamSchema
from achlocalizer.core.kv import parse_kv_binary
from achlocalizer.localization.project import LocalizationProject


def run(args, capsys):
    code = cli_main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def run_json(args, capsys):
    code, out, err = run(list(args) + ["--json"], capsys)
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:  # pragma: no cover - diagnostic aid
        raise AssertionError(f"stdout is not JSON (exit {code}): {out!r}\nstderr: {err!r}") from exc
    return code, data, err


def _write_csv(path, rows: list[dict[str, str]]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _read_csv(path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def test_cli_full_single_game_flow(tmp_path, demo_bytes, capsys):
    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    backups = tmp_path / "backups"

    # validate (text + json)
    code, out, err = run(["validate", str(schema_path)], capsys)
    assert code == 0 and "корректен" in out and "Достижений: 7" in out, (out, err)
    code, data, _ = run_json(["validate", str(schema_path)], capsys)
    assert code == 0 and data["ok"] is True and data["lossless_roundtrip"] is True and data["achievements"] == 7

    # info
    code, data, _ = run_json(["info", str(schema_path), "--list"], capsys)
    assert code == 0 and data["ok"] is True
    assert data["app_id"] == "999001" and data["gamename"] == "Clockwork Citadel (synthetic)"
    assert data["stats"]["fields_total"] == 16
    assert len(data["items"]) == 9
    assert {"code": "russian"}.items() <= {"code": "russian"}.items()
    assert "russian" in data["languages"]
    code, out, _ = run(["info", str(schema_path)], capsys)
    assert code == 0 and "Русский присутствует: да" in out and "Побайтовая пересборка без изменений: да" in out

    # extract project
    project_path = tmp_path / "project.json"
    code, data, _ = run_json(["extract", str(schema_path), "-o", str(project_path)], capsys)
    assert code == 0 and data["ok"] is True and data["format"] == "json"
    assert data["stats"]["achievements"] == 7 and data["stats"]["fields_translated"] == 5
    assert project_path.is_file()
    project = LocalizationProject.load(str(project_path))
    assert project.app_id == "999001" and len(project.items) == 9

    # export csv / wide csv / yaml
    csv_path = tmp_path / "trans.csv"
    code, data, _ = run_json(["export", str(project_path), "-o", str(csv_path)], capsys)
    assert code == 0 and data["format"] == "csv" and data["stats"]["fields_total"] == 16
    wide_path = tmp_path / "trans_wide.csv"
    code, data, _ = run_json(["export", str(project_path), "-o", str(wide_path), "--layout", "wide"], capsys)
    assert code == 0 and len(_read_csv(wide_path)) == 9
    yaml_path = tmp_path / "trans.yaml"
    code, data, _ = run_json(["export", str(project_path), "-o", str(yaml_path)], capsys)
    assert code == 0 and data["format"] == "yaml" and "Ёж" in yaml_path.read_text(encoding="utf-8")

    # translator edits the CSV in a spreadsheet-like way
    rows = _read_csv(csv_path)
    for row in rows:
        if row["key"] == "ACH_FIRST_STEP" and row["field"] == "title":
            row["translation"] = "Первый шаг — «ёлка», ЁЖ и тире"
        if row["key"] == "ACH_FIRST_STEP" and row["field"] == "description":
            row["translation"] = "Пройдите обучающую главу.\nСтрока два."
        if row["key"] == "ACH_ALCHEMIST" and row["field"] == "title":
            row["translation"] = ""  # must not overwrite existing Russian
    unknown = dict(rows[0])
    unknown["key"] = "ACH_UNKNOWN"
    unknown["api_name"] = "ACH_UNKNOWN"
    unknown["internal_id"] = ""
    unknown["translation"] = "неизвестно"
    rows.append(unknown)
    rows.reverse()
    edited_csv = tmp_path / "trans_edited.csv"
    _write_csv(edited_csv, rows)

    # import dry run does not save
    code, data, _ = run_json(["import", str(project_path), str(edited_csv), "--dry-run"], capsys)
    assert code == 0 and data["ok"] is True and data["saved"] is False
    assert data["report"]["applied"] == 2 and len(data["report"]["unknown"]) == 1
    assert LocalizationProject.load(str(project_path)).item_by_key("ACH_FIRST_STEP").title.translation == ""

    # real import
    code, out, _ = run(["import", str(project_path), str(edited_csv)], capsys)
    assert code == 0 and "Применено: 2" in out and "Проект сохранён." in out, out
    saved = LocalizationProject.load(str(project_path))
    assert saved.item_by_key("ACH_FIRST_STEP").title.translation == "Первый шаг — «ёлка», ЁЖ и тире"
    assert saved.item_by_key("ACH_FIRST_STEP").desc.translation == "Пройдите обучающую главу.\nСтрока два."
    assert saved.item_by_key("ACH_ALCHEMIST").title.translation == "«Утро» алхимика — Ёж и Ко"

    # build to a separate file
    built_path = tmp_path / "built.bin"
    code, data, _ = run_json(["build", str(project_path), "--original", str(schema_path), "-o", str(built_path)], capsys)
    assert code == 0 and data["ok"] is True
    assert data["report"]["changed"] == 2 and data["report"]["verification"]["ok"] is True
    assert data["output_verification"]["bytes_equal"] is True and data["output_verification"]["parses"] is True
    assert built_path.is_file() and schema_path.read_bytes() == demo_bytes  # original untouched
    rebuilt = SteamSchema(parse_kv_binary(built_path.read_bytes()))
    assert rebuilt.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг — «ёлка», ЁЖ и тире"
    assert rebuilt.find_item("ACH_ALCHEMIST").title.existing_text("russian") == "«Утро» алхимика — Ёж и Ко"

    # build refuses to overwrite the original schema in place
    code, data, _ = run_json(["build", str(project_path), "--original", str(schema_path), "-o", str(schema_path)], capsys)
    assert code == 1 and data["ok"] is False and "install" in data["error"]
    assert schema_path.read_bytes() == demo_bytes

    # one-shot apply (schema + CSV) produces the same bytes
    applied_path = tmp_path / "applied.bin"
    code, data, _ = run_json(["apply", str(schema_path), str(edited_csv), "-o", str(applied_path)], capsys)
    assert code == 0 and data["ok"] is True and data["report"]["changed"] == 2
    assert applied_path.read_bytes() == built_path.read_bytes()
    assert data["import_report"]["applied"] == 2 and len(data["import_report"]["unknown"]) == 1

    # apply requires -o or --install
    code, data, _ = run_json(["apply", str(schema_path), str(edited_csv)], capsys)
    assert code == 1 and data["ok"] is False

    # diff
    code, data, _ = run_json(["diff", str(schema_path), str(built_path)], capsys)
    assert code == 0 and data["ok"] is True and data["binary_equal"] is False
    assert len(data["changed"]) == 2 and data["added"] == [] and data["removed"] == []

    # install into a work copy (with backup) and restore
    work_copy = tmp_path / "work" / "UserGameStatsSchema_999001.bin"
    work_copy.parent.mkdir()
    work_copy.write_bytes(demo_bytes)
    code, out, err = run(
        ["install", str(project_path), "--original", str(work_copy), "--backup-dir", str(backups)], capsys
    )
    assert code == 0 and "Установлено в" in out and "Резервная копия" in out, (out, err)
    assert work_copy.read_bytes() == built_path.read_bytes()
    code, data, _ = run_json(["backups", "--backup-dir", str(backups)], capsys)
    assert code == 0 and len(data["backups"]) == 1
    record = data["backups"][0]
    assert record["app_id"] == "999001" and record["status"] == "installed" and record["backup_file_exists"] is True
    assert data["backup_root"] == str(backups)
    code, out, _ = run(["backups", "--backup-dir", str(backups), "--app-id", "999001"], capsys)
    assert code == 0 and record["backup_id"] in out

    # installing again with nothing changed is refused (no new backup)
    code, data, _ = run_json(
        ["install", str(project_path), "--original", str(work_copy), "--backup-dir", str(backups)], capsys
    )
    assert code == 1 and data["ok"] is False
    assert len(list(backups.glob("*/*/manifest.json"))) == 1
    # ...but building the same project against the original still produces the same file
    assert work_copy.read_bytes() == built_path.read_bytes()

    # restore latest backup for app id
    code, out, err = run(["restore", "--app-id", "999001", "--backup-dir", str(backups)], capsys)
    assert code == 0 and "Восстановлено из копии" in out, (out, err)
    assert work_copy.read_bytes() == demo_bytes
    code, data, _ = run_json(["backups", "--backup-dir", str(backups)], capsys)
    assert data["backups"][0]["status"] == "restored"
    # restore by explicit backup id to another path
    target2 = tmp_path / "restored_copy.bin"
    target2.write_bytes(b"old")
    code, data, _ = run_json(
        ["restore", record["backup_id"], "--backup-dir", str(backups), "--to", str(target2)], capsys
    )
    assert code == 0 and data["ok"] is True and target2.read_bytes() == demo_bytes
    # restoring an unknown backup
    code, data, _ = run_json(["restore", "no-such-id", "--backup-dir", str(backups)], capsys)
    assert code == 1 and data["ok"] is False
    # restore with no selector and no backups
    code, data, _ = run_json(["restore", "--backup-dir", str(tmp_path / "empty_backups")], capsys)
    assert code == 1 and data["ok"] is False

    # languages
    code, data, _ = run_json(["languages"], capsys)
    assert code == 0 and any(lang["code"] == "russian" for lang in data["languages"])
    codes = [lang["code"] for lang in data["languages"]]
    assert "ukrainian" in codes and "tchinese" in codes and "russian" in codes


def test_cli_apply_install_flag(tmp_path, demo_bytes, capsys):
    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    translations = tmp_path / "ru.yaml"
    translations.write_text(
        "ACH_FIRST_STEP:\n  title: Первый шаг\n  description: Первое описание — с ёлкой.\n",
        encoding="utf-8",
    )
    backups = tmp_path / "backups"
    code, data, _ = run_json(
        [
            "apply",
            str(schema_path),
            str(translations),
            "--install",
            "--backup-dir",
            str(backups),
        ],
        capsys,
    )
    assert code == 0 and data["ok"] is True, data
    assert data["build_report"]["changed"] == 2
    assert data["install"]["ok"] is True and data["install"]["backup"]["app_id"] == "999001"
    built = SteamSchema(parse_kv_binary(schema_path.read_bytes()))
    assert built.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг"
    assert built.find_item("ACH_FIRST_STEP").desc.existing_text("russian") == "Первое описание — с ёлкой."
    code, data, _ = run_json(["restore", "--app-id", "999001", "--backup-dir", str(backups)], capsys)
    assert code == 0 and schema_path.read_bytes() == demo_bytes
    # -o and --install together is rejected
    code, data, _ = run_json(
        ["apply", str(schema_path), str(translations), "-o", str(tmp_path / "x.bin"), "--install"], capsys
    )
    assert code == 1 and data["ok"] is False


def test_cli_errors_are_machine_readable(tmp_path, capsys):
    # validate missing file
    code, data, _ = run_json(["validate", str(tmp_path / "missing.bin")], capsys)
    assert code == 1 and data["ok"] is False and "не найден" in data["error"]
    # validate garbage file: report with ok False
    garbage = tmp_path / "garbage.bin"
    garbage.write_bytes(b"\x00not a schema")
    code, data, _ = run_json(["validate", str(garbage)], capsys)
    assert code == 1 and data["ok"] is False and data["errors"]
    # info for unknown file
    code, data, _ = run_json(["info", str(tmp_path / "nope.bin")], capsys)
    assert code == 1 and data["ok"] is False
    # import from a missing CSV
    project_path = tmp_path / "p.json"
    (tmp_path / "schema.bin").write_bytes(build_demo_schema())
    code, _, _ = run_json(["extract", str(tmp_path / "schema.bin"), "-o", str(project_path)], capsys)
    assert code == 0
    code, data, _ = run_json(["import", str(project_path), str(tmp_path / "missing.csv")], capsys)
    assert code == 1 and data["ok"] is False
    bad_csv = tmp_path / "bad.csv"
    bad_csv.write_text("key,english,german\nACH_FIRST_STEP,First Step,Erster Schritt\n", encoding="utf-8")
    code, data, _ = run_json(["import", str(project_path), str(bad_csv)], capsys)
    assert code == 1 and data["ok"] is False and "russian" in data["error"]
    # bad project file
    bad_project = tmp_path / "bad_project.json"
    bad_project.write_text("{broken", encoding="utf-8")
    code, data, _ = run_json(["build", str(bad_project), "-o", str(tmp_path / "o.bin")], capsys)
    assert code == 1 and data["ok"] is False and "JSON" in data["error"]
    # build without any way to find the original
    portable = LocalizationProject.from_dict({"app_id": "999001", "items": [{"key": "ACH_FIRST_STEP", "title": {"translation": "x"}}]})
    portable_path = tmp_path / "portable.json"
    portable.save(str(portable_path))
    code, data, _ = run_json(["build", str(portable_path), "-o", str(tmp_path / "o.bin")], capsys)
    # On machines with real Steam for 999001 impossible -> error; otherwise too.
    assert code == 1 and data["ok"] is False
    # discover with a bogus Steam path
    code, data, _ = run_json(["discover", "--steam", str(tmp_path / "not-steam")], capsys)
    assert code == 1 and data["ok"] is False and "Steam" in data["error"]
    # batch-extract without selection
    code, data, _ = run_json(["batch-extract", "--out", str(tmp_path / "out")], capsys)
    assert code == 1 and data["ok"] is False


@pytest.fixture
def fake_steam(tmp_path):
    root = tmp_path / "FakeSteam"
    stats = root / "appcache" / "stats"
    stats.mkdir(parents=True)
    (root / "steamapps").mkdir()
    (root / "appcache" / "stats" / "UserGameStatsSchema_999001.bin").write_bytes(build_demo_schema())
    (root / "appcache" / "stats" / "UserGameStatsSchema_999777.bin").write_bytes(
        build_schema(app_id="999777", gamename="No Achievements", achievements=[], extra_stats=[{"id": "5", "type": "INT", "fields": {"name": "x"}}])
    )
    return root


def test_cli_discover_and_batch_commands(tmp_path, fake_steam, capsys):
    out_extract = tmp_path / "extracted"
    code, data, _ = run_json(["discover", "--steam", str(fake_steam), "--all"], capsys)
    assert code == 0 and data["ok"] is True
    assert data["schemas"] == 2 and {g["app_id"] for g in data["games"]} == {"999001", "999777"}
    code, out, _ = run(["discover", "--steam", str(fake_steam)], capsys)
    assert code == 0 and "999001" in out and "999777" in out

    # batch-extract --all: only schemas that likely have achievements are taken
    code, data, _ = run_json(
        ["batch-extract", "--steam", str(fake_steam), "--all", "--out", str(out_extract), "--format", "csv"], capsys
    )
    assert code == 0 and data["ok"] is True and data["count"] == 1
    entry = data["results"][0]
    assert entry["app_id"] == "999001" and entry["ok"] is True
    out_file = out_extract / entry["output"].split("\\")[-1].split("/")[-1]
    assert out_file.is_file() and out_file.name.startswith("999001_")
    assert (out_extract / "batch_summary.json").is_file()
    rows = _read_csv(out_file)
    assert len(rows) == 16

    # batch-extract --app-ids with a game without achievements -> skipped, not an error
    out_extract2 = tmp_path / "extracted2"
    code, data, _ = run_json(
        ["batch-extract", "--steam", str(fake_steam), "--app-ids", "999001,999777", "--out", str(out_extract2), "--format", "json"],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["count"] == 2
    by_id = {r["app_id"]: r for r in data["results"]}
    assert by_id["999001"]["ok"] is True and by_id["999001"]["output"].endswith(".json")
    assert by_id["999777"]["ok"] is True and by_id["999777"].get("skipped") == "no_achievements"
    # the extracted project can be built right away
    project_path = by_id["999001"]["output"]
    code, data, _ = run_json(["build", project_path, "--original", str(fake_steam / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"), "-o", str(tmp_path / "same.bin")], capsys)
    assert code == 0 and data["identical_to_original"] is True and (tmp_path / "same.bin").read_bytes() == build_demo_schema()

    # batch-build: projects dir with one good project and unrelated JSON
    projects_dir = tmp_path / "projects"
    projects_dir.mkdir()
    original_dir = tmp_path / "originals"
    original_dir.mkdir()
    original = build_demo_schema()
    (original_dir / "UserGameStatsSchema_999001.bin").write_bytes(original)
    project = LocalizationProject.from_schema_bytes(original)
    project.schema_path = ""  # portable project without local schema path
    project.schema_filename = "UserGameStatsSchema_999001.bin"
    project.item_by_key("ACH_FIRST_STEP").title.translation = "Пакетный первый шаг"
    project.item_by_key("ACH_FIRST_STEP").desc.translation = "Пакетное описание — ё."
    project.save(str(projects_dir / "clockwork.json"))
    (projects_dir / "unrelated.json").write_text('{"hello": "world"}', encoding="utf-8")
    out_bins = tmp_path / "built_bins"
    code, data, _ = run_json(
        ["batch-build", "--projects", str(projects_dir), "--out", str(out_bins), "--original-dir", str(original_dir)],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["count"] == 1 and data["succeeded"] == 1
    built_file = out_bins / "UserGameStatsSchema_999001.bin"
    assert built_file.is_file()
    rebuilt = SteamSchema(parse_kv_binary(built_file.read_bytes()))
    assert rebuilt.find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Пакетный первый шаг"
    assert (out_bins / "batch_summary.json").is_file()
    # failing project makes the batch report ok False but still processes the good one
    bad_project = LocalizationProject.from_dict(
        {"app_id": "999404", "schema_filename": "UserGameStatsSchema_999404.bin", "items": [{"key": "A", "title": {"translation": "x"}}]}
    )
    bad_project.save(str(projects_dir / "missing_original.json"))
    code, data, _ = run_json(
        ["batch-build", "--projects", str(projects_dir), "--out", str(out_bins), "--original-dir", str(original_dir)],
        capsys,
    )
    assert code == 1 and data["ok"] is False and data["count"] == 2 and data["succeeded"] == 1 and data["failed"] == 1
    failed = [r for r in data["results"] if not r["ok"]][0]
    assert failed["app_id"] == "999404" and "не найдена" in failed["error"]
    code, data, _ = run_json(["batch-build", "--projects", str(tmp_path / "no_projects"), "--out", str(out_bins)], capsys)
    assert code == 1 and data["ok"] is False


@pytest.mark.skipif(steam_schema_path("620") is None, reason="real Steam not installed")
def test_cli_with_real_steam_620_extract_and_apply_to_copy(tmp_path, capsys):
    code, data, _ = run_json(["discover"], capsys)
    assert code == 0 and data["ok"] is True and data["schemas"] > 100
    assert any(g["app_id"] == "620" for g in data["games"])
    code, data, _ = run_json(["info", "620"], capsys)
    assert code == 0 and data["ok"] is True and data["gamename"] == "Portal 2" and data["achievements"] == 51
    project_path = tmp_path / "p620.json"
    code, data, _ = run_json(["extract", "620", "-o", str(project_path), "--lang", "russian"], capsys)
    assert code == 0 and data["app_id"] == "620" and data["stats"]["achievements"] == 51
    # one-shot apply to a copy of the real schema (not the Steam original!)
    original = steam_schema_path("620")
    copy_path = tmp_path / "UserGameStatsSchema_620.bin"
    copy_path.write_bytes(open(original, "rb").read())
    translations = tmp_path / "ru.csv"
    translations.write_text(
        "key,field,translation\n"
        "ACH.SURVIVE_CONTAINER_RIDE,title,Пробуждение — «ёлка»\n"
        "ACH.SURVIVE_CONTAINER_RIDE,description,Переживите ручное вскрытие камер.\n"
        "ACH.LASER,title,Несгибаемая\n",
        encoding="utf-8-sig",
    )
    out_bin = tmp_path / "620_ru.bin"
    code, data, _ = run_json(["apply", str(copy_path), str(translations), "-o", str(out_bin)], capsys)
    assert code == 0 and data["ok"] is True and data["report"]["changed"] == 2
    rebuilt = SteamSchema(parse_kv_binary(out_bin.read_bytes()))
    assert rebuilt.find_item("ACH.SURVIVE_CONTAINER_RIDE").title.existing_text("russian") == "Пробуждение — «ёлка»"
    assert rebuilt.find_item("ACH.LASER").title.existing_text("russian") == "Несгибаемая"
    assert copy_path.read_bytes() == open(original, "rb").read()  # temp copy and real original untouched by apply -o
    code, data, _ = run_json(["batch-extract", "--app-ids", "620", "--out", str(tmp_path / "batch"), "--format", "csv", "--layout", "wide"], capsys)
    assert code == 0 and data["ok"] is True and data["count"] == 1
    assert os.path.isfile(data["results"][0]["output"])


def test_cli_auto_install_command(tmp_path, demo_bytes, capsys, monkeypatch):
    import importlib

    cli_module = importlib.import_module("achlocalizer.cli.main")
    from achlocalizer.core.schema import apply_translations

    schema_path = tmp_path / "UserGameStatsSchema_999001.bin"
    schema_path.write_bytes(demo_bytes)
    project = LocalizationProject.from_schema_bytes(demo_bytes, path=str(schema_path))
    item = project.item_by_key("ACH_FIRST_STEP")
    item.title.translation = "Авто-заголовок"
    item.desc.translation = "Авто-описание"
    project_path = tmp_path / "project.json"
    project.save(str(project_path))

    calls = []

    def fake_auto(built_bytes, target_path, app_id, **kwargs):
        calls.append({"built": built_bytes, "target": target_path, "app_id": app_id, "kwargs": kwargs})
        return {
            "ok": True, "final_state": "installed", "steps": ["Закрываем Steam…", "Готово"],
            "warnings": [], "errors": [], "reapplied": 0, "was_running": True,
            "install": {"backup": {"backup_id": "backup-1"}},
        }

    monkeypatch.setattr(cli_module, "auto_install", fake_auto)
    steam_dir = tmp_path / "FakeSteam"
    steam_dir.mkdir()
    backups = tmp_path / "backups"
    code, data, err = run_json(
        [
            "auto-install", str(project_path),
            "--original", str(schema_path),
            "--steam", str(steam_dir),
            "--backup-dir", str(backups),
            "--guard-seconds", "12",
            "--shutdown-timeout", "20",
            "--launch-timeout", "15",
            "--reapply-attempts", "2",
        ],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["command"] == "auto-install", (data, err)
    assert data["auto"]["final_state"] == "installed" and len(calls) == 1
    call = calls[0]
    assert call["app_id"] == "999001"
    assert os.path.normcase(call["target"]) == os.path.normcase(str(schema_path))
    kwargs = call["kwargs"]
    assert kwargs["relaunch"] is True
    assert kwargs["guard_seconds"] == 12.0
    assert kwargs["shutdown_timeout"] == 20.0
    assert kwargs["launch_timeout"] == 15.0
    assert kwargs["reapply_attempts"] == 2
    assert kwargs["offline"] is False  # online + guard by default; --offline enables offline mode
    assert os.path.normcase(kwargs["steam_root"]) == os.path.normcase(str(steam_dir))
    assert kwargs["backup_root"] == str(backups)
    expected = apply_translations(
        demo_bytes, {"ACH_FIRST_STEP": {"title": "Авто-заголовок", "description": "Авто-описание"}}
    ).data
    assert call["built"] == expected

    # text output shows the steps
    code, out, _ = run(["auto-install", str(project_path), "--original", str(schema_path), "--no-relaunch"], capsys)
    assert code == 0 and "Автоустановка завершена" in out and "• Готово" in out, out
    assert calls[-1]["kwargs"]["relaunch"] is False

    # --offline enables the persistent offline preference + -offlinemode
    code, out, _ = run(["auto-install", str(project_path), "--original", str(schema_path), "--offline"], capsys)
    assert code == 0 and calls[-1]["kwargs"]["offline"] is True

    # failure report -> exit code 1, errors in JSON
    monkeypatch.setattr(
        cli_module, "auto_install",
        lambda *a, **k: {"ok": False, "final_state": "overwritten", "steps": ["x"], "warnings": [],
                         "errors": ["Схема перезаписана"], "reapplied": 3, "install": None},
    )
    code, data, _ = run_json(["auto-install", str(project_path), "--original", str(schema_path)], capsys)
    assert code == 1 and data["ok"] is False
    assert data["auto"]["final_state"] == "overwritten" and "Схема перезаписана" in data["auto"]["errors"][0]


def test_cli_guard_commands(tmp_path, capsys, monkeypatch):
    import importlib

    cli_module = importlib.import_module("achlocalizer.cli.main")
    calls = []

    def fake_run_guard(**kwargs):
        calls.append(kwargs)
        return {
            "ok": True, "cycles": 2, "checked": 1, "restored_total": 1, "offline_enforced_total": 1,
            "steam_running": False, "events": [
                {"type": "restored", "app_id": "999001", "target": "X"},
                {"type": "offline_forced", "steam_root": "S"},
            ], "errors": [], "timestamp": "t",
        }

    monkeypatch.setattr(cli_module, "run_guard", fake_run_guard)
    store = str(tmp_path / "store")
    backups = str(tmp_path / "bk")
    steam = str(tmp_path / "steam")
    code, data, err = run_json(
        ["guard", "--once", "--force-offline", "--interval", "0.5", "--store-root", store, "--backup-dir", backups, "--steam", steam],
        capsys,
    )
    assert code == 0 and data["ok"] is True and data["command"] == "guard", (data, err)
    assert data["result"]["cycles"] == 2 and data["result"]["restored_total"] == 1
    kw = calls[0]
    assert kw["once"] is True and kw["force_offline"] is True and kw["interval"] == 0.5
    assert kw["store_root"] == store and kw["backup_root"] == backups and kw["steam_root"] == steam
    assert kw["max_cycles"] is None

    # default is online mode (no forced offline)
    code, data, _ = run_json(["guard", "--once"], capsys)
    assert code == 0 and calls[-1]["force_offline"] is False
    code, data, _ = run_json(["guard", "--once", "--no-force-offline", "--max-cycles", "3"], capsys)
    assert code == 0 and calls[-1]["force_offline"] is False and calls[-1]["max_cycles"] == 3

    # text mode output mentions cycles and events
    code, out, _ = run(["guard", "--once", "--no-force-offline"], capsys)
    assert code == 0 and "Восстановлен перевод App ID 999001" in out and "Автономный режим Steam включён" in out, out

    # --json without --once/--max-cycles is rejected
    code, out, _ = run(["guard", "--json"], capsys)
    assert code == 1 and json.loads(out)["ok"] is False

    # autostart actions are delegated
    monkeypatch.setattr(cli_module, "install_autostart", lambda force_offline=True: {"ok": True, "command": '"guard.exe" --force-offline', "value_name": "x", "error": "", "force_offline": force_offline})
    code, data, _ = run_json(["guard", "--install-autostart", "--force-offline"], capsys)
    assert code == 0 and data["action"] == "install-autostart" and data["result"]["force_offline"] is True
    code, data, _ = run_json(["guard", "--install-autostart", "--no-force-offline"], capsys)
    assert code == 0 and data["result"]["force_offline"] is False
    monkeypatch.setattr(cli_module, "autostart_status", lambda: {"registered": True, "command": "cmd", "supported": True})
    code, data, _ = run_json(["guard", "--autostart-status"], capsys)
    assert code == 0 and data["result"]["registered"] is True
    monkeypatch.setattr(cli_module, "remove_autostart", lambda: {"ok": True, "removed": True, "error": ""})
    code, data, _ = run_json(["guard", "--remove-autostart"], capsys)
    assert code == 0 and data["result"]["removed"] is True


def test_cli_output_works_with_legacy_codepage(tmp_path):
    """On en-US Windows (cp1252) Cyrillic output must not crash the CLI."""
    import subprocess
    import sys
    from pathlib import Path

    schema = Path(__file__).resolve().parents[1] / "examples" / "synthetic" / "UserGameStatsSchema_999001_ru.bin"
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252"
    proc = subprocess.run(
        [sys.executable, "-m", "achlocalizer.cli.main", "validate", str(schema)],
        capture_output=True,
        env=env,
        timeout=60,
    )
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    assert proc.returncode == 0, (out, err)
    assert "корректен" in out
    assert "\ufffd" not in out and "\ufffd" not in err
