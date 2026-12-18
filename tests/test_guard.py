"""Tests for the persistent translation guard and forced offline mode."""

from __future__ import annotations

import os

import pytest

from helpers import build_demo_schema
from achlocalizer.core.backup import sha256_bytes, sha256_file
from achlocalizer.steam import guard
from achlocalizer.steam.guard import (
    autostart_command,
    autostart_status,
    guard_pass,
    install_autostart,
    list_installed,
    register_installed,
    remove_autostart,
    run_guard,
    unregister_installed,
)

LOGINUSERS_TEMPLATE = (
    '"users"\n{\n'
    '\t"76561198000000001"\n\t{\n\t\t{\n'
    '\t\t\t"AccountName"\t\t"first"\n'
    '\t\t\t"RememberPassword"\t\t"1"\n'
    '\t\t\t"WantsOfflineMode"\t\t"{offline}"\n'
    '\t\t\t"SkipOfflineModeWarning"\t\t"{offline}"\n'
    '\t\t\t"AutoLogin"\t\t"1"\n'
    '\t\t}\n\t}\n}\n'
)


def make_steam_root(tmp_path, *, offline_flags: str = "0"):
    root = tmp_path / "Steam"
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "appcache" / "stats").mkdir(parents=True, exist_ok=True)
    (root / "config" / "loginusers.vdf").write_text(
        LOGINUSERS_TEMPLATE.replace("{offline}", offline_flags), encoding="utf-8", newline=""
    )
    return root


def loginusers_text(root) -> str:
    return (root / "config" / "loginusers.vdf").read_text(encoding="utf-8")


# ======================================================================
# installed translations store
# ======================================================================
def test_register_list_and_unregister(tmp_path):
    store = str(tmp_path / "installed")
    built = build_demo_schema()
    target = str(tmp_path / "UserGameStatsSchema_999001.bin")
    meta = register_installed("999001", built, target, store_root=store, source="project.json")
    assert meta["app_id"] == "999001" and meta["sha256"] == sha256_bytes(built) and meta["size"] == len(built)
    assert meta["target_path"] == os.path.abspath(target)
    entries = list_installed(store)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.app_id == "999001" and entry.sha256 == sha256_bytes(built)
    assert open(entry.built_path, "rb").read() == built
    assert entry.source == "project.json"
    # re-register replaces the stored translation
    built2 = build_demo_schema(gamename="Updated")
    register_installed("999001", built2, target, store_root=store)
    entries2 = list_installed(store)
    assert len(entries2) == 1 and entries2[0].sha256 == sha256_bytes(built2)
    assert unregister_installed("999001", store_root=store) is True
    assert list_installed(store) == []
    assert unregister_installed("999001", store_root=store) is False
    with pytest.raises(ValueError):
        register_installed("../evil", built, target, store_root=store)
    with pytest.raises(ValueError):
        register_installed("999001", b"", target, store_root=store)


# ======================================================================
# guard_pass: restoring overwritten schemas
# ======================================================================
def test_guard_restores_overwritten_translation(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "is_steam_running", lambda: False)
    steam = make_steam_root(tmp_path)
    target = steam / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"
    original = build_demo_schema()
    built = build_demo_schema(gamename="Translated Gamename")  # different bytes = translation installed
    target.write_bytes(built)
    store = str(tmp_path / "installed")
    register_installed("999001", built, str(target), store_root=store)
    # Steam overwrites the schema with some other bytes (e.g. original)
    target.write_bytes(original)
    result = guard_pass(store_root=store, force_offline=False, steam_root=str(steam), write_log=False)
    assert result["ok"] is True
    assert result["restored"] == 1 and result["checked"] == 1
    assert [e["type"] for e in result["events"]] == ["restored"]
    assert result["events"][0]["app_id"] == "999001"
    assert result["events"][0]["previous_sha256"] == sha256_bytes(original)
    assert target.read_bytes() == built
    # second pass: file already matches, nothing to do
    result2 = guard_pass(store_root=store, force_offline=False, steam_root=str(steam), write_log=False)
    assert result2["ok"] is True and result2["restored"] == 0 and result2["events"] == []


def test_guard_relocates_missing_target_under_steam_root(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "is_steam_running", lambda: False)
    steam = make_steam_root(tmp_path)
    live = steam / "appcache" / "stats" / "UserGameStatsSchema_999002.bin"
    built = build_demo_schema(app_id="999002", gamename="Moved Steam")
    live.write_bytes(b"stale bytes")
    store = str(tmp_path / "installed")
    register_installed("999002", built, str(tmp_path / "old_drive" / "UserGameStatsSchema_999002.bin"), store_root=store)
    result = guard_pass(store_root=store, force_offline=False, steam_root=str(steam), write_log=False)
    assert result["restored"] == 1
    assert live.read_bytes() == built


# ======================================================================
# guard_pass: forcing offline mode
# ======================================================================
def test_guard_forces_offline_only_while_steam_is_closed(monkeypatch, tmp_path):
    steam = make_steam_root(tmp_path, offline_flags="0")
    target = steam / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"
    built = build_demo_schema()
    target.write_bytes(built)
    store = str(tmp_path / "installed")
    backups = str(tmp_path / "backups")
    register_installed("999001", built, str(target), store_root=store)

    # Steam running: loginusers.vdf must not be touched.
    monkeypatch.setattr(guard, "is_steam_running", lambda: True)
    res_running = guard_pass(store_root=store, backup_root=backups, force_offline=True, steam_root=str(steam), write_log=False)
    assert res_running["ok"] is True and res_running["steam_running"] is True
    assert res_running["offline_enforced"] is False and res_running["events"] == []
    assert '"WantsOfflineMode"\t\t"0"' in loginusers_text(steam)
    assert guard.autostart_status.__module__  # no-op, keeps imports explicit

    # Steam closed: WantsOfflineMode / SkipOfflineModeWarning set to 1, with backup of loginusers.vdf.
    monkeypatch.setattr(guard, "is_steam_running", lambda: False)
    res_closed = guard_pass(store_root=store, backup_root=backups, force_offline=True, steam_root=str(steam), write_log=False)
    assert res_closed["ok"] is True and res_closed["offline_enforced"] is True
    assert [e["type"] for e in res_closed["events"]] == ["offline_forced"]
    text = loginusers_text(steam)
    assert text.count('"WantsOfflineMode"\t\t"1"') == 1
    assert text.count('"SkipOfflineModeWarning"\t\t"1"') == 1
    backup_path = res_closed["events"][0]["backup_path"]
    assert backup_path and os.path.isfile(backup_path)
    assert '"WantsOfflineMode"\t\t"0"' in open(backup_path, encoding="utf-8").read()
    assert os.path.dirname(backup_path).endswith(os.path.join("backups", "steam-config"))

    # Already forced -> no change, no backup, no event.
    res_again = guard_pass(store_root=store, backup_root=backups, force_offline=True, steam_root=str(steam), write_log=False)
    assert res_again["ok"] is True and res_again["offline_enforced"] is False and res_again["events"] == []


def test_guard_defaults_to_online_mode(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "is_steam_running", lambda: False)
    steam = make_steam_root(tmp_path, offline_flags="0")
    target = steam / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"
    built = build_demo_schema()
    target.write_bytes(built)
    store = str(tmp_path / "installed")
    register_installed("999001", built, str(target), store_root=store)
    # default (no force_offline argument): Steam stays online, loginusers is untouched
    res = guard_pass(store_root=store, steam_root=str(steam), write_log=False)
    assert res["ok"] is True and res["force_offline"] is False
    assert res["offline_enforced"] is False
    assert '\"WantsOfflineMode\"\t\t\"0\"' in loginusers_text(steam)
    # the overwritten schema is still restored without touching Steam config
    target.write_bytes(b"overwritten by steam")
    res2 = guard_pass(store_root=store, steam_root=str(steam), write_log=False)
    assert res2["restored"] == 1 and target.read_bytes() == built
    assert res2["offline_enforced"] is False
    # autostart command defaults to online mode too
    assert autostart_command()[-1] == "--no-force-offline"
    assert autostart_command(force_offline=True)[-1] == "--force-offline"


def test_guard_without_force_offline_leaves_loginusers(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "is_steam_running", lambda: False)
    steam = make_steam_root(tmp_path, offline_flags="0")
    target = steam / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"
    built = build_demo_schema()
    target.write_bytes(built)
    store = str(tmp_path / "installed")
    register_installed("999001", built, str(target), store_root=store)
    res = guard_pass(store_root=store, force_offline=False, steam_root=str(steam), write_log=False)
    assert res["ok"] is True and res["offline_enforced"] is False
    assert '"WantsOfflineMode"\t\t"0"' in loginusers_text(steam)


# ======================================================================
# error handling / multiple translations / logging
# ======================================================================
def test_guard_multiple_translations_missing_target_and_corrupt_store(monkeypatch, tmp_path):
    monkeypatch.setattr(guard, "is_steam_running", lambda: False)
    steam = make_steam_root(tmp_path)
    store = str(tmp_path / "installed")
    # app 1: overwritten -> restored
    target1 = steam / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"
    built1 = build_demo_schema()
    target1.write_bytes(b"overwritten")
    register_installed("999001", built1, str(target1), store_root=store)
    # app 2: target missing -> reported, not an error
    built2 = build_demo_schema(app_id="999002", gamename="Missing")
    register_installed("999002", built2, str(tmp_path / "gone" / "UserGameStatsSchema_999002.bin"), store_root=store)
    # app 3: stored built file corrupted -> error
    target3 = steam / "appcache" / "stats" / "UserGameStatsSchema_999003.bin"
    built3 = build_demo_schema(app_id="999003", gamename="Corrupt")
    target3.write_bytes(b"overwritten too")
    register_installed("999003", built3, str(target3), store_root=store)
    entry3 = [e for e in list_installed(store) if e.app_id == "999003"][0]
    with open(entry3.built_path, "wb") as fh:
        fh.write(b"corrupted store file")

    log_path = str(tmp_path / "guard.log")
    monkeypatch.setenv("ACHLOC_GUARD_LOG", log_path)
    result = guard_pass(store_root=store, force_offline=False, steam_root=str(steam), write_log=True)
    assert result["ok"] is False and result["restored"] == 1
    kinds = sorted(e["type"] for e in result["events"])
    assert kinds == ["missing_target", "restored"]
    assert target1.read_bytes() == built1
    assert target3.read_bytes() == b"overwritten too"  # corrupt store never overwrites live file
    assert any("повреждён" in e for e in result["errors"])
    assert os.path.isfile(log_path)
    log_text = open(log_path, encoding="utf-8").read()
    assert "restored" in log_text and "999001" in log_text and "error" in log_text


def test_run_guard_once_cycles_and_interrupt(monkeypatch, tmp_path):
    calls: list[dict] = []

    def fake_pass(**kwargs):
        calls.append(kwargs)
        return {
            "ok": True, "timestamp": "t", "checked": 0, "restored": 1, "offline_enforced": len(calls) == 1,
            "steam_running": False, "force_offline": kwargs.get("force_offline"), "steam_roots": [], "events": [], "errors": [],
        }

    monkeypatch.setattr(guard, "guard_pass", fake_pass)
    once = run_guard(once=True, force_offline=False, interval=0.01, sleep=lambda s: None)
    assert once["cycles"] == 1 and len(calls) == 1 and calls[0]["force_offline"] is False
    assert once["restored_total"] == 1 and once["offline_enforced_total"] == 1

    calls.clear()
    two = run_guard(max_cycles=2, force_offline=True, interval=0.01, sleep=lambda s: None)
    assert two["cycles"] == 2 and two["restored_total"] == 2 and two["offline_enforced_total"] == 1

    # KeyboardInterrupt during sleep stops the loop gracefully and returns the summary
    calls.clear()

    def interrupting_sleep(seconds):
        raise KeyboardInterrupt

    interrupted = run_guard(max_cycles=5, force_offline=True, interval=0.01, sleep=interrupting_sleep)
    assert interrupted["cycles"] == 1 and len(calls) == 1


def test_guard_main_argument_parsing(monkeypatch, tmp_path):
    captured = []

    def fake_run(**kwargs):
        captured.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(guard, "run_guard", fake_run)
    assert guard.main(["--once", "--no-force-offline", "--interval", "0.5", "--steam", str(tmp_path)]) == 0
    assert captured[-1]["once"] is True and captured[-1]["force_offline"] is False
    assert captured[-1]["interval"] == 0.5 and captured[-1]["steam_root"] == str(tmp_path)
    assert guard.main([]) == 0
    assert captured[-1]["once"] is False and captured[-1]["force_offline"] is False
    assert guard.main(["--force-offline"]) == 0
    assert captured[-1]["once"] is False and captured[-1]["force_offline"] is True


# ======================================================================
# autostart command and HKCU Run registry
# ======================================================================
def test_autostart_command_frozen_and_source(monkeypatch, tmp_path):
    cmd = autostart_command(force_offline=True)
    assert "achlocalizer.cli" in cmd and cmd[-2:] == ["guard", "--force-offline"] or cmd[-1] == "--force-offline"
    assert "--force-offline" in cmd
    cmd_off = autostart_command(force_offline=False)
    assert cmd_off[-1] == "--no-force-offline"

    # Frozen build: prefers the windowed AchLocalizer-Guard.exe next to the CLI folder.
    dist = tmp_path / "dist"
    cli_dir = dist / "achloc"
    guard_dir = dist / "AchLocalizer-Guard"
    cli_dir.mkdir(parents=True)
    guard_dir.mkdir(parents=True)
    guard_exe = guard_dir / "AchLocalizer-Guard.exe"
    guard_exe.write_bytes(b"MZ")
    monkeypatch.setattr(guard.sys, "frozen", True, raising=False)
    monkeypatch.setattr(guard.sys, "executable", str(cli_dir / "achloc.exe"))
    frozen_cmd = autostart_command(force_offline=True)
    assert frozen_cmd == [str(guard_exe), "--force-offline"]
    # Without the guard exe the frozen CLI falls back to its own `guard` subcommand.
    guard_exe.unlink()
    fallback = autostart_command(force_offline=False)
    assert fallback == [str(cli_dir / "achloc.exe"), "guard", "--no-force-offline"]


def test_autostart_registry_roundtrip_on_windows(tmp_path):
    if os.name != "nt":
        pytest.skip("HKCU Run registry test is Windows-only")
    import winreg

    test_key = r"Software\AchLocalizer-Test-Guard"
    try:
        status0 = autostart_status(run_key=test_key, value_name="GuardTest")
        assert status0["supported"] is True and status0["registered"] is False
        res = install_autostart(
            command=[r"C:\Program Files\AchLocalizer Guard\guard.exe", "--force-offline"],
            run_key=test_key, value_name="GuardTest",
        )
        assert res["ok"] is True, res
        status1 = autostart_status(run_key=test_key, value_name="GuardTest")
        assert status1["registered"] is True
        assert status1["command"] == r'"C:\Program Files\AchLocalizer Guard\guard.exe" --force-offline'
        removed = remove_autostart(run_key=test_key, value_name="GuardTest")
        assert removed["ok"] is True and removed["removed"] is True
        assert autostart_status(run_key=test_key, value_name="GuardTest")["registered"] is False
        # removing again is harmless
        removed2 = remove_autostart(run_key=test_key, value_name="GuardTest")
        assert removed2["ok"] is True and removed2["removed"] is False
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_key)
        except OSError:
            pass


def test_autostart_non_windows_reports_unsupported(monkeypatch):
    monkeypatch.setattr(guard.os, "name", "posix")
    res = install_autostart(command=["guard"])
    assert res["ok"] is False and "только в Windows" in res["error"]
    assert remove_autostart()["ok"] is False
    status = autostart_status()
    assert status["supported"] is False and status["registered"] is False
