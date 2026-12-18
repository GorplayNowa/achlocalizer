"""Tests for the automatic Steam install (close Steam → install → offline relaunch → guard)."""

from __future__ import annotations

import os
import shutil

import pytest

from helpers import build_demo_schema
from achlocalizer.core.backup import list_backups, sha256_bytes
from achlocalizer.core.schema import apply_translations
from achlocalizer.steam import autoinstall, control
from achlocalizer.steam.autoinstall import auto_install, infer_steam_root


@pytest.fixture
def built(demo_bytes) -> bytes:
    result = apply_translations(
        demo_bytes,
        {"ACH_FIRST_STEP": {"title": "Первый шаг — авто", "description": "Описание для автоустановки."}},
    )
    assert result.ok and result.data
    return result.data


@pytest.fixture
def target(tmp_path, demo_bytes):
    path = tmp_path / "UserGameStatsSchema_999001.bin"
    path.write_bytes(demo_bytes)
    return str(path)


@pytest.fixture
def fake_steam_root(tmp_path):
    root = tmp_path / "Steam"
    root.mkdir()
    (root / "steam.exe").write_bytes(b"MZ")
    return str(root)


# ======================================================================
# steam.control
# ======================================================================
def test_infer_steam_root_and_executable(tmp_path, fake_steam_root):
    target = os.path.join(fake_steam_root, "appcache", "stats", "UserGameStatsSchema_999001.bin")
    assert os.path.normcase(infer_steam_root(target)) == os.path.normcase(fake_steam_root)
    assert infer_steam_root(os.path.join(str(tmp_path), "work", "schema.bin")) is None
    assert infer_steam_root("") is None
    assert os.path.normcase(control.steam_executable(fake_steam_root)) == os.path.normcase(
        os.path.join(fake_steam_root, "steam.exe")
    )
    assert control.steam_executable(str(tmp_path / "no-steam")) is None
    assert control.steam_executable(None) is None


def test_shutdown_steam_when_not_running(fake_steam_root):
    calls = []
    rep = control.shutdown_steam(
        fake_steam_root, is_running=lambda: False, run=lambda *a, **k: calls.append(a)
    )
    assert rep["ok"] is True and rep["was_running"] is False
    assert calls == []


def test_shutdown_steam_sends_shutdown_and_waits(fake_steam_root):
    state = {"running": True}
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        state["running"] = False  # Steam reacts to -shutdown

    clock = [0.0]
    rep = control.shutdown_steam(
        fake_steam_root,
        timeout=5.0,
        poll_interval=0.5,
        is_running=lambda: state["running"],
        run=fake_run,
        sleep=lambda s: clock.__setitem__(0, clock[0] + s),
        now=lambda: clock[0],
    )
    assert rep["ok"] is True and rep["was_running"] is True
    assert commands == [[os.path.join(fake_steam_root, "steam.exe"), "-shutdown"]]
    assert rep["waited_seconds"] == 0.0
    assert rep["error"] == ""


def test_shutdown_steam_times_out_and_never_pretends_success(fake_steam_root):
    clock = [0.0]
    rep = control.shutdown_steam(
        fake_steam_root,
        timeout=1.0,
        poll_interval=0.5,
        is_running=lambda: True,
        run=lambda *a, **k: None,
        sleep=lambda s: clock.__setitem__(0, clock[0] + s),
        now=lambda: clock[0],
    )
    assert rep["ok"] is False and rep["was_running"] is True
    assert "не завершил работу" in rep["error"]


def test_shutdown_steam_missing_exe_and_command_failure(tmp_path):
    rep = control.shutdown_steam(str(tmp_path), is_running=lambda: True, run=lambda *a, **k: None)
    assert rep["ok"] is False and "Не найден исполняемый файл Steam" in rep["error"]

    root = tmp_path / "Steam"
    root.mkdir()
    (root / "steam.exe").write_bytes(b"MZ")

    def boom(*args, **kwargs):
        raise OSError("access denied")

    rep2 = control.shutdown_steam(str(root), is_running=lambda: True, run=boom)
    assert rep2["ok"] is False and "access denied" in rep2["error"]


def test_launch_steam_offline_uses_offlinemode_flag(fake_steam_root):
    commands = []

    class Proc:
        pid = 4321

    def fake_popen(command, **kwargs):
        commands.append((command, kwargs))
        return Proc()

    rep = control.launch_steam_offline(fake_steam_root, popen=fake_popen)
    assert rep["ok"] is True and rep["pid"] == 4321
    assert rep["command"] == [os.path.join(fake_steam_root, "steam.exe"), "-offlinemode"]
    assert rep["args"] == ["-offlinemode"]
    assert commands[0][0] == rep["command"]
    assert rep["error"] == ""

    rep2 = control.launch_steam_offline(None, popen=fake_popen)
    assert rep2["ok"] is False and "steam.exe" in rep2["error"]

    normal = control.launch_steam(fake_steam_root, popen=fake_popen)
    assert normal["ok"] is True and normal["command"] == [os.path.join(fake_steam_root, "steam.exe")]
    assert normal["args"] == []

    def boom(*a, **k):
        raise OSError("no such file")

    rep3 = control.launch_steam_offline(fake_steam_root, popen=boom)
    assert rep3["ok"] is False and "no such file" in rep3["error"]


def test_wait_for_steam_started():
    clock = [0.0]
    state = {"running": False}

    def fake_sleep(seconds):
        clock[0] += seconds
        state["running"] = True

    assert control.wait_for_steam_started(
        timeout=5.0, poll_interval=0.5, is_running=lambda: state["running"],
        sleep=fake_sleep, now=lambda: clock[0],
    ) is True
    clock2 = [0.0]
    assert control.wait_for_steam_started(
        timeout=1.0, poll_interval=0.5, is_running=lambda: False,
        sleep=lambda s: clock2.__setitem__(0, clock2[0] + s), now=lambda: clock2[0],
    ) is False


# ======================================================================
# steam.autoinstall
# ======================================================================
def _patch_steam(monkeypatch, *, running=False, shutdown_ok=True, launch_ok=True, on_launch=None, pref_ok=True):
    state = {
        "running": running, "events": [], "shutdown_calls": [], "launch_calls": [], "wait_calls": [],
        "pref_calls": [],
    }

    def fake_running():
        return state["running"]

    def fake_pref(steam_root, enabled=True, backup_root=None, **kwargs):
        state["pref_calls"].append((steam_root, enabled, backup_root))
        state["events"].append("preference")
        if not pref_ok:
            return {"ok": False, "error": "нет loginusers.vdf", "changed": 0, "backup_path": "", "file": ""}
        return {
            "ok": True, "changed": 1, "fields": 1,
            "backup_path": os.path.join(str(backup_root or ""), "steam-config", "loginusers-test.vdf"),
            "error": "",
        }

    def fake_shutdown(steam_root, **kwargs):
        state["shutdown_calls"].append((steam_root, kwargs))
        state["events"].append("shutdown")
        if shutdown_ok:
            state["running"] = False
            return {"ok": True, "was_running": True, "waited_seconds": 1.0, "error": ""}
        return {"ok": False, "was_running": True, "waited_seconds": 45.0, "error": "Steam не завершил работу"}

    def fake_launch(steam_root, *, offline=False, **kwargs):
        state["launch_calls"].append((steam_root, {"offline": offline, **kwargs}))
        state["events"].append("launch")
        if not launch_ok:
            return {"ok": False, "error": "нет steam.exe", "command": [], "exe": "", "pid": None}
        if on_launch is not None:
            on_launch()
        state["running"] = True
        command = ["steam.exe", "-offlinemode"] if offline else ["steam.exe"]
        return {"ok": True, "command": command, "exe": "steam.exe", "pid": 1, "args": command[1:]}

    def fake_wait(**kwargs):
        state["wait_calls"].append(kwargs)
        return True

    monkeypatch.setattr(autoinstall, "is_steam_running", fake_running)
    monkeypatch.setattr(autoinstall, "shutdown_steam", fake_shutdown)
    monkeypatch.setattr(autoinstall, "set_steam_offline_preference", fake_pref)
    monkeypatch.setattr(autoinstall, "launch_steam", fake_launch)
    monkeypatch.setattr(autoinstall, "wait_for_steam_started", fake_wait)
    return state


def test_auto_install_not_running_launches_online_and_guards(
    monkeypatch, tmp_path, target, built, demo_bytes, fake_steam_root
):
    state = _patch_steam(monkeypatch, running=False)
    backup_root = str(tmp_path / "backups")
    seen = []
    report = auto_install(
        built,
        target,
        "999001",
        backup_root=backup_root,
        steam_root=fake_steam_root,
        guard_seconds=0.05,
        poll_interval=0.01,
        progress=seen.append,
    )
    assert report["ok"] is True, report
    assert report["final_state"] == "installed"
    assert report["was_running"] is False
    assert report["offline"] is False and report["offline_preference"] is None
    assert report["relaunch"] is True and report["steam_started"] is True
    assert report["reapplied"] == 0 and report["guard_events"] == []
    assert open(target, "rb").read() == built
    assert report["final_sha256"] == report["installed_sha256"]
    assert report["steam_root"] == fake_steam_root
    # shutdown was not needed, online relaunch (no loginusers change)
    assert state["shutdown_calls"] == []
    assert state["pref_calls"] == []
    assert state["events"] == ["launch"]
    assert state["launch_calls"] and state["launch_calls"][0][0] == fake_steam_root
    assert state["launch_calls"][0][1]["offline"] is False
    assert len(list_backups(backup_root)) == 1
    assert seen and any("обычном режиме" in m for m in seen)
    assert any("Готово" in s for s in report["steps"])


def test_auto_install_offline_option_sets_preference_and_launches_offline(
    monkeypatch, tmp_path, target, built, demo_bytes, fake_steam_root
):
    state = _patch_steam(monkeypatch, running=False)
    backup_root = str(tmp_path / "backups")
    seen = []
    report = auto_install(
        built,
        target,
        "999001",
        backup_root=backup_root,
        steam_root=fake_steam_root,
        offline=True,
        guard_seconds=0.05,
        poll_interval=0.01,
        progress=seen.append,
    )
    assert report["ok"] is True, report
    assert report["offline"] is True
    assert report["offline_preference"]["ok"] is True
    assert state["pref_calls"] == [(fake_steam_root, True, backup_root)]
    assert state["events"] == ["preference", "launch"]
    assert state["launch_calls"][0][1]["offline"] is True
    assert report["launch"]["command"] == ["steam.exe", "-offlinemode"]
    assert seen and any("автономном" in m for m in seen)


def test_auto_install_closes_running_steam_then_installs_and_reapplies_on_overwrite(
    monkeypatch, tmp_path, target, built, demo_bytes, fake_steam_root
):
    # Simulate Steam going online and rewriting the original right after launch.
    def steam_overwrites():
        with open(target, "wb") as fh:
            fh.write(demo_bytes)

    state = _patch_steam(monkeypatch, running=True, on_launch=steam_overwrites)
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built,
        target,
        "999001",
        backup_root=backup_root,
        steam_root=fake_steam_root,
        guard_seconds=0.08,
        poll_interval=0.01,
        reapply_attempts=2,
    )
    assert report["ok"] is True, report
    assert report["was_running"] is True
    assert report["offline"] is False
    assert report["steam_closed"]["ok"] is True
    assert state["events"] == ["shutdown", "launch"]
    assert state["pref_calls"] == []
    assert state["launch_calls"][0][1]["offline"] is False
    assert report["reapplied"] == 1
    assert len(report["guard_events"]) == 1
    assert report["guard_events"][0]["event"] == "overwritten"
    assert report["guard_events"][0]["action"] == "reapplied"
    assert open(target, "rb").read() == built
    assert report["final_state"] == "installed"
    # backups: original, (Steam-restored original captured before reapply)
    assert len(list_backups(backup_root)) == 2
    assert any("повторно" in w for w in report["warnings"])


def test_auto_install_aborts_without_touching_file_if_steam_cannot_be_closed(
    monkeypatch, tmp_path, target, built, demo_bytes, fake_steam_root
):
    state = _patch_steam(monkeypatch, running=True, shutdown_ok=False)
    backup_root = str(tmp_path / "backups")
    report = auto_install(built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root, guard_seconds=0.01)
    assert report["ok"] is False
    assert any("Не удалось закрыть Steam" in e for e in report["errors"])
    assert report["install"] is None
    assert state["launch_calls"] == []
    assert open(target, "rb").read() == demo_bytes
    assert list_backups(backup_root) == []


def test_auto_install_relaunch_false_only_installs(monkeypatch, tmp_path, target, built, fake_steam_root):
    state = _patch_steam(monkeypatch, running=False)
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root, relaunch=False, guard_seconds=0.01
    )
    assert report["ok"] is True and report["final_state"] == "installed"
    assert report["relaunch"] is False
    assert state["launch_calls"] == []
    assert open(target, "rb").read() == built


def test_auto_install_gives_up_if_steam_keeps_overwriting(
    monkeypatch, tmp_path, target, built, demo_bytes, fake_steam_root
):
    _patch_steam(monkeypatch, running=False)
    real_install = autoinstall.install_schema

    def install_and_steam_overwrites(built_bytes, target_path, app_id, backup_root=None):
        result = real_install(built_bytes, target_path, app_id, backup_root)
        # whatever was installed is immediately replaced by the "online Steam" again
        with open(target_path, "wb") as fh:
            fh.write(demo_bytes)
        return result

    monkeypatch.setattr(autoinstall, "install_schema", install_and_steam_overwrites)
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built,
        target,
        "999001",
        backup_root=backup_root,
        steam_root=fake_steam_root,
        guard_seconds=0.05,
        poll_interval=0.01,
        reapply_attempts=1,
    )
    assert report["ok"] is False
    assert report["final_state"] == "overwritten"
    assert report["reapplied"] == 1
    assert any("несколько раз подряд" in e for e in report["errors"])
    assert report["guard_events"][-1]["action"] == "give_up"
    assert open(target, "rb").read() == demo_bytes


def test_auto_install_install_failure_does_not_launch(monkeypatch, tmp_path, target, built, fake_steam_root):
    state = _patch_steam(monkeypatch, running=False)
    backup_root = str(tmp_path / "backups")

    def failing_install(*args, **kwargs):
        return {"ok": False, "errors": ["не удалось записать схему"], "backup": None}

    monkeypatch.setattr(autoinstall, "install_schema", failing_install)
    report = auto_install(built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root, guard_seconds=0.01)
    assert report["ok"] is False
    assert report["install"] is not None and report["install"]["ok"] is False
    assert any("не удалось записать" in e for e in report["errors"])
    assert state["launch_calls"] == []
    assert list_backups(backup_root) == []


def test_auto_install_launch_failure_warns_but_keeps_installed_file(
    monkeypatch, tmp_path, target, built, fake_steam_root
):
    _patch_steam(monkeypatch, running=False, launch_ok=False)
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root, guard_seconds=0.02, poll_interval=0.01
    )
    assert report["ok"] is True and report["final_state"] == "installed"
    assert report["relaunch"] is False
    assert report["steam_started"] is None
    assert any("не удалось запустить" in w.lower() for w in report["warnings"])
    assert open(target, "rb").read() == built


def test_auto_install_missing_target(tmp_path, built, fake_steam_root):
    report = auto_install(built, str(tmp_path / "missing.bin"), "999001", steam_root=fake_steam_root, guard_seconds=0.01)
    assert report["ok"] is False
    assert any("не найден" in e.lower() for e in report["errors"])


def test_auto_install_warns_if_offline_preference_cannot_be_set(
    monkeypatch, tmp_path, target, built, fake_steam_root
):
    state = _patch_steam(monkeypatch, running=False, pref_ok=False)
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root, offline=True, guard_seconds=0.02, poll_interval=0.01
    )
    assert report["ok"] is True and report["final_state"] == "installed"
    assert report["offline_preference"]["ok"] is False
    assert any("автономный режим" in w.lower() and "loginusers" in w for w in report["warnings"])
    assert state["pref_calls"] == [(fake_steam_root, True, backup_root)]
    assert open(target, "rb").read() == built


def test_set_steam_offline_preference_patches_both_fields_and_backs_up(tmp_path):
    root = tmp_path / "Steam"
    config = root / "config"
    config.mkdir(parents=True)
    loginusers = config / "loginusers.vdf"
    original = (
        '"users"\r\n{\r\n'
        '\t"76561198000000001"\r\n\t{\r\n\t\t{\r\n'
        '\t\t\t"AccountName"\t\t"first"\r\n'
        '\t\t\t"RememberPassword"\t\t"1"\r\n'
        '\t\t\t"MostRecent"\t\t"1"\r\n'
        '\t\t\t"WantsOfflineMode"\t\t"0"\r\n'
        '\t\t\t"SkipOfflineModeWarning"\t\t"0"\r\n'
        '\t\t\t"AutoLogin"\t\t"1"\r\n\t\t}\r\n\t}\r\n'
        '\t"76561198000000002"\r\n\t{\r\n\t\t{\r\n'
        '\t\t\t"AccountName"\t\t"second"\r\n'
        '\t\t\t"RememberPassword"\t\t"1"\r\n'
        '\t\t\t"MostRecent"\t\t"0"\r\n'
        '\t\t\t"WantsOfflineMode"\t\t"0"\r\n'
        '\t\t\t"SkipOfflineModeWarning"\t\t"0"\r\n'
        '\t\t\t"AutoLogin"\t\t"0"\r\n\t\t}\r\n\t}\r\n'
        '}\r\n'
    )
    loginusers.write_bytes(original.encode("utf-8"))
    backup_root = tmp_path / "backups"
    rep = control.set_steam_offline_preference(
        str(root), True, backup_root=str(backup_root), timestamp="20261218-070000"
    )
    assert rep["ok"] is True, rep
    assert rep["changed"] == 2 and rep["fields"] == 2
    assert rep["account"] == "76561198000000001" and rep["account_name"] == "first"
    assert rep["backup_path"].endswith(os.path.join("steam-config", "loginusers-20261218-070000.vdf"))
    assert open(rep["backup_path"], "rb").read() == original.encode("utf-8")
    text = loginusers.read_bytes().decode("utf-8")
    # only the selected (MostRecent=1) account is changed; the second account stays untouched
    assert text.count('"WantsOfflineMode"\t\t"1"') == 1
    assert text.count('"SkipOfflineModeWarning"\t\t"1"') == 1
    assert text.count('"WantsOfflineMode"\t\t"0"') == 1
    first_block = text.split('"76561198000000002"')[0]
    second_block = '"76561198000000002"' + text.split('"76561198000000002"')[1]
    assert '"WantsOfflineMode"\t\t"1"' in first_block and '"SkipOfflineModeWarning"\t\t"1"' in first_block
    assert '"WantsOfflineMode"\t\t"0"' in second_block and '"SkipOfflineModeWarning"\t\t"0"' in second_block
    assert original.split('"76561198000000002"')[1] == text.split('"76561198000000002"')[1]  # second account byte-identical
    assert '\r\n' in text  # CRLF preserved
    assert '"AccountName"\t\t"first"' in text and '"AutoLogin"\t\t"1"' in text
    # second call: already enabled -> no change, no new backup needed
    rep2 = control.set_steam_offline_preference(str(root), True, backup_root=str(backup_root), timestamp="20261218-070001")
    assert rep2["ok"] is True and rep2["changed"] == 0 and rep2["backup_path"] == ""
    # explicit account selection changes only the chosen account
    rep_second = control.set_steam_offline_preference(str(root), True, account="second", backup_root=str(backup_root), timestamp="20261218-070003")
    assert rep_second["ok"] is True and rep_second["account"] == "76561198000000002"
    text_second = loginusers.read_bytes().decode("utf-8")
    assert text_second.count('"WantsOfflineMode"\t\t"1"') == 2
    # disabling for the selected account sets only its fields back to 0
    rep3 = control.set_steam_offline_preference(str(root), False, backup_root=str(backup_root), timestamp="20261218-070002")
    assert rep3["ok"] is True and rep3["changed"] == 2
    text3 = loginusers.read_bytes().decode("utf-8")
    first_block3 = text3.split('"76561198000000002"')[0]
    assert '"WantsOfflineMode"\t\t"0"' in first_block3 and '"WantsOfflineMode"\t\t"1"' not in first_block3
    # restore original loginusers.vdf from backup
    restored = control.restore_loginusers_backup(str(root), rep["backup_path"])
    assert restored["ok"] is True
    assert loginusers.read_bytes() == original.encode("utf-8")


def test_set_steam_offline_preference_inserts_missing_fields_and_handles_errors(tmp_path):
    # File without the offline fields but with RememberPassword: fields are inserted.
    root = tmp_path / "Steam"
    (root / "config").mkdir(parents=True)
    loginusers = root / "config" / "loginusers.vdf"
    loginusers.write_text(
        '"users"\n{\n\t"1"\n\t{\n\t\t{\n\t\t\t"RememberPassword"\t\t"1"\n\t\t}\n\t}\n}\n',
        encoding="utf-8",
        newline="",
    )
    rep = control.set_steam_offline_preference(str(root), True, backup_root=str(tmp_path / "bk"))
    assert rep["ok"] is True and rep["changed"] == 2
    text = loginusers.read_text(encoding="utf-8")
    assert '"WantsOfflineMode"\t\t"1"' in text and '"SkipOfflineModeWarning"\t\t"1"' in text
    assert os.path.isfile(rep["backup_path"])

    # Missing file / missing root / file without any known fields -> clear errors.
    rep2 = control.set_steam_offline_preference(str(tmp_path / "nope"), True)
    assert rep2["ok"] is False and "не найден" in rep2["error"]
    assert control.set_steam_offline_preference(None, True)["ok"] is False
    (root / "config" / "loginusers.vdf").write_text('"users" { }\n', encoding="utf-8")
    rep3 = control.set_steam_offline_preference(str(root), True, backup_root=str(tmp_path / "bk"))
    assert rep3["ok"] is False and ("не найдено ни одного аккаунта" in rep3["error"] or "не найдены поля" in rep3["error"])


def test_set_steam_offline_preference_ambiguous_account_is_not_modified(tmp_path):
    root = tmp_path / "Steam"
    (root / "config").mkdir(parents=True)
    loginusers = root / "config" / "loginusers.vdf"
    original = (
        '"users"\n{\n'
        '\t"76561198000000001"\n\t{\n\t\t{\n\t\t\t"AccountName"\t\t"first"\n\t\t\t"RememberPassword"\t\t"1"\n\t\t}\n\t}\n'
        '\t"76561198000000002"\n\t{\n\t\t{\n\t\t\t"AccountName"\t\t"second"\n\t\t\t"RememberPassword"\t\t"1"\n\t\t}\n\t}\n'
        '}\n'
    )
    loginusers.write_text(original, encoding="utf-8", newline="")
    rep = control.set_steam_offline_preference(str(root), True, backup_root=str(tmp_path / "bk"))
    assert rep["ok"] is False and "несколько аккаунтов" in rep["error"].lower()
    assert rep["backup_path"] == ""
    assert loginusers.read_text(encoding="utf-8") == original
    # selecting a missing account -> refusal
    rep_missing = control.set_steam_offline_preference(str(root), True, account="nobody", backup_root=str(tmp_path / "bk"))
    assert rep_missing["ok"] is False and "не найден" in rep_missing["error"].lower()
    assert loginusers.read_text(encoding="utf-8") == original
    # explicit selection works and inserts missing fields into that account only
    rep_second = control.set_steam_offline_preference(str(root), True, account="76561198000000002", backup_root=str(tmp_path / "bk"))
    assert rep_second["ok"] is True and rep_second["changed"] == 2
    text = loginusers.read_text(encoding="utf-8")
    first_block = text.split('"76561198000000002"')[0]
    assert "WantsOfflineMode" not in first_block  # first account untouched


def test_auto_install_accepts_already_installed_translation(
    monkeypatch, tmp_path, target, built, fake_steam_root
):
    state = _patch_steam(monkeypatch, running=False)
    with open(target, "wb") as fh:
        fh.write(built)  # translation is already in the schema
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root, guard_seconds=0.02, poll_interval=0.01
    )
    assert report["ok"] is True and report["final_state"] == "installed"
    assert report["already_installed"] is True
    assert report["reapplied"] == 0 and report["guard_events"] == []
    assert report["install"]["skipped"] == "already_installed"
    assert report["install"]["backup"] is None
    assert report["install"]["installed_sha256"] == sha256_bytes(built)
    # no filesystem backup was needed, but relaunch + guard still happened
    assert list_backups(backup_root) == []
    assert state["events"] == ["launch"]
    assert state["pref_calls"] == []
    assert report["offline_preference"] is None
    assert any("уже находится в схеме" in step for step in report["steps"])
    assert open(target, "rb").read() == built


def test_auto_install_already_installed_reapplies_if_steam_overwrites(
    monkeypatch, tmp_path, target, built, demo_bytes, fake_steam_root
):
    _patch_steam(monkeypatch, running=False, on_launch=lambda: open(target, "wb").write(demo_bytes))
    with open(target, "wb") as fh:
        fh.write(built)
    backup_root = str(tmp_path / "backups")
    report = auto_install(
        built, target, "999001", backup_root=backup_root, steam_root=fake_steam_root,
        guard_seconds=0.06, poll_interval=0.01, reapply_attempts=2,
    )
    assert report["ok"] is True and report["final_state"] == "installed"
    assert report["already_installed"] is True
    assert report["reapplied"] == 1
    assert report["guard_events"][0]["action"] == "reapplied"
    assert report["install"].get("skipped") != "already_installed"  # latest install is the re-apply with backup
    assert len(list_backups(backup_root)) == 1
    assert open(target, "rb").read() == built
    assert any("повторно" in w for w in report["warnings"])


def test_auto_install_already_installed_without_relaunch(monkeypatch, tmp_path, target, built, fake_steam_root):
    state = _patch_steam(monkeypatch, running=False)
    with open(target, "wb") as fh:
        fh.write(built)
    report = auto_install(
        built, target, "999001", backup_root=str(tmp_path / "backups"), steam_root=fake_steam_root,
        relaunch=False, guard_seconds=0.01,
    )
    assert report["ok"] is True and report["already_installed"] is True
    assert report["final_state"] == "installed"
    assert state["launch_calls"] == []
