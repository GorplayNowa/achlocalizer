"""Tests for backup, verified install and restore (always on temp copies)."""

from __future__ import annotations

import json
import os

import pytest

from helpers import build_demo_schema
from achlocalizer.core import backup as backup_mod
from achlocalizer.core.backup import (
    BackupError,
    annotate_current_file_states,
    atomic_write,
    create_backup,
    default_backup_root,
    get_backup,
    install_schema,
    list_backups,
    restore_backup,
    sha256_bytes,
    sha256_file,
)
from achlocalizer.core.schema import SteamSchema, apply_translations, validate_bytes
from achlocalizer.core.kv import parse_kv_binary


@pytest.fixture
def backup_root(tmp_path):
    return str(tmp_path / "backups")


@pytest.fixture
def target(tmp_path, demo_bytes):
    path = tmp_path / "UserGameStatsSchema_999001.bin"
    path.write_bytes(demo_bytes)
    return str(path)


def _built(demo_bytes: bytes, app_id: str = "999001") -> bytes:
    result = apply_translations(
        demo_bytes,
        {"ACH_FIRST_STEP": {"title": "Первый шаг — «ёлка»", "description": "Описание с тире — и кавычками."}},
    )
    assert result.ok, result.errors
    return result.data


def test_default_backup_root_uses_localappdata(monkeypatch, tmp_path):
    monkeypatch.setenv("ACHLOC_BACKUP_DIR", str(tmp_path / "custom"))
    assert default_backup_root() == str(tmp_path / "custom")
    monkeypatch.delenv("ACHLOC_BACKUP_DIR")
    root = default_backup_root()
    assert "AchLocalizer" in root or "achlocalizer" in root


def test_create_backup_records_hash_and_copy(tmp_path, backup_root, target, demo_bytes):
    record = create_backup(target, "999001", backup_root)
    assert record.app_id == "999001"
    assert record.sha256 == sha256_bytes(demo_bytes)
    assert record.size == len(demo_bytes)
    assert os.path.isfile(record.backup_path)
    assert open(record.backup_path, "rb").read() == demo_bytes
    assert record.original_path == os.path.abspath(target)
    manifest = json.loads(open(record.metadata_path, encoding="utf-8").read())
    assert manifest["backup_id"] == record.backup_id
    assert manifest["sha256"] == record.sha256
    assert manifest["status"] == "backed_up"
    records = list_backups(backup_root)
    assert [r.backup_id for r in records] == [record.backup_id]
    assert list_backups(backup_root, "999001") and not list_backups(backup_root, "620")
    assert get_backup(record.backup_id, backup_root).sha256 == record.sha256
    with pytest.raises(BackupError):
        get_backup("no-such-backup", backup_root)
    with pytest.raises(BackupError):
        create_backup(str(tmp_path / "missing.bin"), "999001", backup_root)


def test_install_backs_up_writes_verifies_and_restores(tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    report = install_schema(built, target, "999001", backup_root)
    assert report["ok"] is True, report["errors"]
    assert open(target, "rb").read() == built
    backup = report["backup"]
    assert open(backup["backup_path"], "rb").read() == demo_bytes
    assert backup["sha256"] == sha256_bytes(demo_bytes)
    v = report["verification"]
    assert v["bytes_equal"] and v["sha256_matches"] and v["parses"] and v["app_id_matches"]
    assert v["achievements"] == 7
    assert report["installed_sha256"] == sha256_bytes(built)
    assert any("Steam" in w for w in report["warnings"])
    record = get_backup(backup["backup_id"], backup_root)
    assert record.status == "installed"
    assert record.installed_sha256 == sha256_bytes(built)
    # installed file passes full validation and contains the translation
    check = validate_bytes(open(target, "rb").read())
    assert check["ok"] and check["lossless_roundtrip"]
    assert SteamSchema(parse_kv_binary(open(target, "rb").read())).find_item("ACH_FIRST_STEP").title.existing_text("russian") == "Первый шаг — «ёлка»"

    # restore
    restored = restore_backup(record.backup_id, backup_root=backup_root)
    assert restored["ok"] is True, restored["errors"]
    assert restored["target_path"] == os.path.abspath(target)
    assert open(target, "rb").read() == demo_bytes
    assert restored["sha256"] == sha256_bytes(demo_bytes)
    assert restored["verification"]["parses"] is True
    record2 = get_backup(record.backup_id, backup_root)
    assert record2.status == "restored"
    assert record2.restored_at


def test_install_refuses_identical_invalid_or_wrong_app(tmp_path, backup_root, target, demo_bytes):
    # identical bytes: nothing to install, no backup made
    report = install_schema(demo_bytes, target, "999001", backup_root)
    assert report["ok"] is False
    assert any("совпадает" in e for e in report["errors"])
    assert list_backups(backup_root) == []
    assert open(target, "rb").read() == demo_bytes

    # garbage "built" data: refused before backup
    report2 = install_schema(b"garbage", target, "999001", backup_root)
    assert report2["ok"] is False
    assert list_backups(backup_root) == []
    assert open(target, "rb").read() == demo_bytes

    # built schema for another game: refused
    other = apply_translations(
        build_demo_schema(app_id="620"),
        {"ACH_FIRST_STEP": {"title": "Другая игра", "description": ""}},
    ).data
    report3 = install_schema(other, target, "999001", backup_root)
    assert report3["ok"] is False
    assert any("App ID" in e for e in report3["errors"])
    assert list_backups(backup_root) == []
    assert open(target, "rb").read() == demo_bytes

    # target that is not a valid schema: refused
    bad_target = tmp_path / "UserGameStatsSchema_999009.bin"
    bad_target.write_bytes(b"not a schema at all")
    good_for_other = _built(build_demo_schema(app_id="999009"))
    report4 = install_schema(good_for_other, str(bad_target), "999009", backup_root)
    assert report4["ok"] is False
    assert bad_target.read_bytes() == b"not a schema at all"
    assert list_backups(backup_root) == []

    # missing target
    report5 = install_schema(good_for_other, str(tmp_path / "nope.bin"), "999009", backup_root)
    assert report5["ok"] is False


def test_install_aborts_if_target_changes_after_backup(monkeypatch, tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    changed_bytes = build_demo_schema(app_id="999001", gamename="Changed By Steam")
    real_create = backup_mod.create_backup

    def fake_create(original_path, app_id, root=None, *, original_bytes=None):
        record = real_create(original_path, app_id, root, original_bytes=original_bytes)
        # Simulate Steam updating the schema while we were creating the backup.
        with open(original_path, "wb") as fh:
            fh.write(changed_bytes)
        return record

    monkeypatch.setattr(backup_mod, "create_backup", fake_create)
    report = install_schema(built, target, "999001", backup_root)
    assert report["ok"] is False
    assert any("изменился" in e for e in report["errors"])
    assert open(target, "rb").read() == changed_bytes  # the newer file is not overwritten
    records = list_backups(backup_root)
    assert len(records) == 1
    assert open(records[0].backup_path, "rb").read() == demo_bytes


def test_install_auto_rollback_when_verification_fails(monkeypatch, tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    real_verify = backup_mod._verify_installed

    def broken_verify(path, expected, app_id):
        result = real_verify(path, expected, app_id)
        result["bytes_equal"] = False
        result["error"] = "смоделированная ошибка проверки"
        return result

    monkeypatch.setattr(backup_mod, "_verify_installed", broken_verify)
    report = install_schema(built, target, "999001", backup_root)
    assert report["ok"] is False
    assert report["restored_from_backup"] is True
    assert any("восстановлен" in e for e in report["errors"])
    assert open(target, "rb").read() == demo_bytes  # rolled back
    records = list_backups(backup_root)
    assert records[0].status == "rolled_back"
    assert open(records[0].backup_path, "rb").read() == demo_bytes


def test_restore_rejects_corrupted_backup_and_missing_destination(tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    install = install_schema(built, target, "999001", backup_root)
    assert install["ok"]
    record = get_backup(install["backup"]["backup_id"], backup_root)

    # corrupt the backup file -> restore must refuse and leave the target as is
    with open(record.backup_path, "ab") as fh:
        fh.write(b"corruption")
    bad = restore_backup(record, backup_root=backup_root)
    assert bad["ok"] is False
    assert any("повреждена" in e for e in bad["errors"])
    assert open(target, "rb").read() == built

    # valid backup to a non-existent folder -> clear error, target untouched
    record2 = create_backup(target, "999001", backup_root)
    missing = restore_backup(record2, target_path=str(tmp_path / "no_such_dir" / "x.bin"), backup_root=backup_root)
    assert missing["ok"] is False
    assert any("не существует" in e for e in missing["errors"])

    # restore to another existing path
    other_dir = tmp_path / "elsewhere"
    other_dir.mkdir()
    other_file = other_dir / "UserGameStatsSchema_999001.bin"
    other_file.write_bytes(b"placeholder")
    ok = restore_backup(record2, target_path=str(other_file), backup_root=backup_root)
    assert ok["ok"] is True, ok["errors"]
    assert other_file.read_bytes() == built  # backup of the *modified* file at that point

    # unknown backup id
    nope = restore_backup("unknown-id", backup_root=backup_root)
    assert nope["ok"] is False and "не найдена" in nope["errors"][0]


def test_atomic_write_and_hash_helpers(tmp_path):
    path = tmp_path / "a" / "b" / "file.bin"
    atomic_write(str(path), b"hello")
    assert path.read_bytes() == b"hello"
    atomic_write(str(path), b"bye")
    assert path.read_bytes() == b"bye"
    assert not [p for p in os.listdir(path.parent) if p.endswith(".tmp")]
    assert sha256_file(str(path)) == sha256_bytes(b"bye")


def test_install_warns_when_steam_is_running(monkeypatch, tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    monkeypatch.setattr(backup_mod, "is_steam_running", lambda: True)
    report = install_schema(built, target, "999001", backup_root)
    assert report["ok"] is True
    assert report["steam_running"] is True
    assert any("автономном режиме" in w and "Steam сейчас запущен" in w for w in report["warnings"])
    # fresh target for the second case
    target2 = tmp_path / "second" / "UserGameStatsSchema_999001.bin"
    target2.parent.mkdir()
    target2.write_bytes(demo_bytes)
    monkeypatch.setattr(backup_mod, "is_steam_running", lambda: False)
    report2 = install_schema(built, str(target2), "999001", backup_root)
    assert report2["ok"] is True
    assert report2["steam_running"] is False
    assert not any("Steam сейчас запущен" in w for w in report2["warnings"])


def test_backup_record_reports_current_file_state(tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    install = install_schema(built, target, "999001", backup_root)
    assert install["ok"]
    backup_id = install["backup"]["backup_id"]
    record = get_backup(backup_id, backup_root)
    d = record.to_dict()
    assert d["current_file_state"] == "installed"
    assert d["current_file_sha256"] == sha256_bytes(built)
    # simulate Steam rewriting the cache back to the original
    with open(target, "wb") as fh:
        fh.write(demo_bytes)
    d2 = get_backup(backup_id, backup_root).to_dict()
    assert d2["current_file_state"] == "original"
    assert d2["current_file_sha256"] == record.sha256
    # some third-party change
    with open(target, "wb") as fh:
        fh.write(build_demo_schema(gamename="Changed by Steam"))
    assert get_backup(backup_id, backup_root).to_dict()["current_file_state"] == "changed"
    # missing file
    os.unlink(target)
    assert get_backup(backup_id, backup_root).to_dict()["current_file_state"] == "missing"
    # manifest on disk does not store the volatile diagnostics
    manifest = json.loads(open(record.metadata_path, encoding="utf-8").read())
    assert "current_file_state" not in manifest and "backup_file_exists" not in manifest


def test_annotate_current_file_states_matches_earlier_backup(tmp_path, backup_root, target, demo_bytes):
    built = _built(demo_bytes)
    first = install_schema(built, target, "999001", backup_root)
    assert first["ok"]
    built2 = apply_translations(
        demo_bytes, {"ACH_FIRST_STEP": {"title": "Другой заголовок", "description": "Другое описание"}}
    ).data
    second = install_schema(built2, target, "999001", backup_root)
    assert second["ok"]
    second_id = second["backup"]["backup_id"]
    # The second backup captured the already-modified file, not the pristine original.
    assert second["backup"]["sha256"] == sha256_bytes(built)

    # Simulate Steam restoring the pristine original: the current file matches an
    # *earlier* backup copy, so the diagnosis for the newest record is "original".
    with open(target, "wb") as fh:
        fh.write(demo_bytes)
    annotated = {d["backup_id"]: d for d in annotate_current_file_states(list_backups(backup_root, "999001"))}
    assert annotated[second_id]["current_file_state"] == "original"
    assert annotated[second_id]["current_file_sha256"] == sha256_bytes(demo_bytes)
    assert annotated[first["backup"]["backup_id"]]["current_file_state"] == "original"

    # A file matching the newest installed version is reported as "installed".
    with open(target, "wb") as fh:
        fh.write(built2)
    annotated2 = {d["backup_id"]: d for d in annotate_current_file_states(list_backups(backup_root, "999001"))}
    assert annotated2[second_id]["current_file_state"] == "installed"
    # An unrelated third-party change is still "changed".
    with open(target, "wb") as fh:
        fh.write(build_demo_schema(gamename="Third Party"))
    annotated3 = {d["backup_id"]: d for d in annotate_current_file_states(list_backups(backup_root, "999001"))}
    assert annotated3[second_id]["current_file_state"] == "changed"


def test_process_detection_helpers(monkeypatch):
    from achlocalizer.core import processes

    assert processes.is_process_running("") is False

    # tasklist output parsing (Windows branch)
    class FakeCompleted:
        returncode = 0
        stdout = b'"steam.exe","1234","Console","1","200 000 K"\r\n'

    monkeypatch.setattr(processes.subprocess, "run", lambda *a, **k: FakeCompleted())
    assert processes._windows_tasklist("steam.exe") is True
    FakeCompleted.stdout = b'INFO: No tasks are running which match the specified criteria.\r\n'
    assert processes._windows_tasklist("steam.exe") is False
    FakeCompleted.returncode = 1
    assert processes._windows_tasklist("steam.exe") is None

    def boom(*a, **k):
        raise OSError("tasklist is not available")

    monkeypatch.setattr(processes.subprocess, "run", boom)
    assert processes._windows_tasklist("steam.exe") is None
    # a failed check never raises and is treated as "not running"
    monkeypatch.setattr(processes.os, "name", "nt")
    assert processes.is_process_running("steam.exe") is False
    # is_steam_running() queries the right executable name
    monkeypatch.setattr(processes, "is_process_running", lambda name: name == "steam.exe")
    assert processes.is_steam_running() is True
    monkeypatch.setattr(processes, "is_process_running", lambda name: False)
    assert processes.is_steam_running() is False
