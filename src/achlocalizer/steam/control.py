"""Control of the local Steam client: graceful shutdown and offline relaunch.

Used by :mod:`achlocalizer.steam.autoinstall` to automate the order that
makes a local schema translation actually show up in Steam:

1. close Steam gracefully with ``steam.exe -shutdown`` and wait until the
   process is gone (editing while Steam runs is pointless: it keeps the schema
   in memory and rewrites it from Steam servers on its next online start);
2. install the translated schema (done by the caller, with backup/verification);
3. start Steam again with ``-offlinemode`` — the flag is documented right in
   ``SteamUI.dll`` ("Always attempt to start in offline mode." → ``-offlinemode``)
   so the client does not refresh ``appcache\\stats`` from Steam servers.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from typing import Any, Callable, Optional

from ..core.backup import atomic_write, default_backup_root
from ..core.processes import is_steam_running

__all__ = [
    "OFFLINE_FLAG",
    "SteamControlError",
    "steam_executable",
    "loginusers_path",
    "set_steam_offline_preference",
    "shutdown_steam",
    "launch_steam",
    "launch_steam_offline",
    "wait_for_steam_started",
]

#: Steam client flag that makes it attempt to start in offline mode.
OFFLINE_FLAG = "-offlinemode"


class SteamControlError(RuntimeError):
    """Raised for invalid Steam control requests."""


def steam_executable(steam_root: Optional[str]) -> Optional[str]:
    """Locate ``steam.exe`` (Windows) or the Steam launcher (POSIX)."""
    if not steam_root:
        return None
    root = os.path.abspath(steam_root)
    if os.name == "nt":
        for name in ("steam.exe", "Steam.exe"):
            candidate = os.path.join(root, name)
            if os.path.isfile(candidate):
                return candidate
        return None
    for relative in ("steam.sh", "steam", os.path.join("bin", "steam")):
        candidate = os.path.join(root, relative)
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("steam")


def _no_window_kwargs() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}


def loginusers_path(steam_root: Optional[str]) -> Optional[str]:
    if not steam_root:
        return None
    return os.path.join(os.path.abspath(steam_root), "config", "loginusers.vdf")


def set_steam_offline_preference(
    steam_root: Optional[str],
    enabled: bool = True,
    *,
    backup_root: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> dict[str, Any]:
    """Write Steam's persistent offline-mode preference into ``loginusers.vdf``.

    Passing ``-offlinemode`` on the command line alone is not enough on current
    Steam builds: the client still logs in online.  The actual offline switch
    is per-account in ``config\\loginusers.vdf``::

        "WantsOfflineMode"        "1"
        "SkipOfflineModeWarning"  "1"

    (the same values Steam writes when the user picks «Перейти в автономный
    режим»).  Steam must be closed while editing the file.  The original file
    is copied to ``<backup_root>/steam-config/loginusers-<timestamp>.vdf``
    before it is changed.
    """
    report: dict[str, Any] = {
        "ok": False,
        "file": "",
        "value": "1" if enabled else "0",
        "changed": 0,
        "fields": 0,
        "backup_path": "",
        "error": "",
    }
    path = loginusers_path(steam_root)
    if not path:
        report["error"] = "Не указана папка Steam"
        return report
    report["file"] = path
    if not os.path.isfile(path):
        report["error"] = f"Файл конфигурации входа Steam не найден: {path}"
        return report
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        report["error"] = f"Не удалось прочитать {path}: {exc}"
        return report
    value = "1" if enabled else "0"
    new_text, count_offline = re.subn(
        r'("WantsOfflineMode"\s+)"[01]"', lambda m: m.group(1) + '"' + value + '"', text
    )
    new_text, count_warning = re.subn(
        r'("SkipOfflineModeWarning"\s+)"[01]"', lambda m: m.group(1) + '"' + value + '"', new_text
    )
    if count_offline == 0:
        # Older / unusual files may lack the fields: add them after RememberPassword.
        newline = "\r\n" if "\r\n" in text else "\n"

        def add_fields(match: "re.Match[str]") -> str:
            indent = match.group(1)
            return (
                match.group(0)
                + f'{indent}"WantsOfflineMode"\t\t"{value}"{newline}'
                + f'{indent}"SkipOfflineModeWarning"\t\t"{value}"{newline}'
            )

        new_text, count_offline = re.subn(
            r'(?m)^([ \t]*)"RememberPassword"[ \t]+"[01]"[ \t]*\r?\n', add_fields, new_text
        )
        count_warning = count_offline
        if count_offline == 0:
            report["error"] = (
                "В loginusers.vdf не найдены поля RememberPassword/WantsOfflineMode; "
                "автономный режим нельзя включить автоматически."
            )
            return report
    report["fields"] = count_offline
    if new_text == text:
        report["ok"] = True
        report["changed"] = 0
        return report
    base = os.path.abspath(backup_root) if backup_root else default_backup_root()
    config_dir = base if os.path.basename(base).lower() == "steam-config" else os.path.join(base, "steam-config")
    try:
        os.makedirs(config_dir, exist_ok=True)
        stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = os.path.join(config_dir, f"loginusers-{stamp}.vdf")
        suffix = 2
        while os.path.exists(backup_path):
            backup_path = os.path.join(config_dir, f"loginusers-{stamp}-{suffix}.vdf")
            suffix += 1
        with open(backup_path, "wb") as fh:
            fh.write(raw)
        with open(backup_path, "rb") as fh:
            if fh.read() != raw:
                report["error"] = "Резервная копия loginusers.vdf повреждена при записи"
                return report
        report["backup_path"] = backup_path
    except OSError as exc:
        report["error"] = f"Не удалось сохранить резервную копию loginusers.vdf: {exc}"
        return report
    try:
        atomic_write(path, new_text.encode("utf-8"))
    except OSError as exc:
        report["error"] = f"Не удалось записать {path}: {exc}"
        return report
    report["ok"] = True
    report["changed"] = max(count_offline, count_warning)
    return report


def shutdown_steam(
    steam_root: Optional[str],
    *,
    timeout: float = 45.0,
    poll_interval: float = 0.5,
    is_running: Optional[Callable[[], bool]] = None,
    run: Optional[Callable[..., Any]] = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Gracefully close the running Steam client and wait until it exits.

    Returns a JSON-friendly report.  If Steam is not running, ``ok`` is True
    with ``was_running: false`` and no command is executed.  If Steam does not
    exit within ``timeout`` seconds the report has ``ok: false`` and a clear
    error; the caller must not modify files in that case.
    """
    checker = is_running or is_steam_running
    runner = run or subprocess.run
    report: dict[str, Any] = {
        "ok": False,
        "was_running": False,
        "exe": "",
        "command": [],
        "waited_seconds": 0.0,
        "error": "",
    }
    if not checker():
        report["ok"] = True
        return report
    report["was_running"] = True
    exe = steam_executable(steam_root)
    if not exe:
        report["error"] = (
            "Не найден исполняемый файл Steam (steam.exe). Укажите --steam или закройте Steam вручную "
            "(меню Steam → Выход) и повторите."
        )
        return report
    report["exe"] = exe
    command = [exe, "-shutdown"]
    report["command"] = command
    started = now()
    try:
        runner(command, capture_output=True, timeout=15, **_no_window_kwargs())
    except (OSError, subprocess.SubprocessError) as exc:
        report["error"] = f"Не удалось отправить Steam команду закрытия (-shutdown): {exc}"
        return report
    while now() - started < timeout:
        if not checker():
            report["ok"] = True
            report["waited_seconds"] = round(now() - started, 1)
            return report
        sleep(poll_interval)
    report["waited_seconds"] = round(now() - started, 1)
    report["error"] = (
        f"Steam не завершил работу за {timeout:.0f} с. Закройте его вручную (меню Steam → Выход) и повторите."
    )
    return report


def launch_steam(
    steam_root: Optional[str],
    *,
    offline: bool = False,
    extra_args: tuple[str, ...] = (),
    popen: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """Start Steam detached from this process (optionally with ``-offlinemode``)."""
    args = ([OFFLINE_FLAG] if offline else []) + list(extra_args)
    report: dict[str, Any] = {"ok": False, "exe": "", "command": [], "args": args, "pid": None, "error": ""}
    exe = steam_executable(steam_root)
    if not exe:
        report["error"] = (
            "Не найден steam.exe для автоматического запуска Steam. "
            "Запустите Steam вручную."
        )
        return report
    command = [exe, *args]
    starter = popen or subprocess.Popen
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        kwargs["close_fds"] = True
    else:
        kwargs["start_new_session"] = True
        kwargs["close_fds"] = True
    try:
        process = starter(command, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        report["error"] = f"Не удалось запустить Steam: {exc}"
        return report
    report["ok"] = True
    report["exe"] = exe
    report["command"] = command
    report["pid"] = getattr(process, "pid", None)
    return report


def launch_steam_offline(
    steam_root: Optional[str],
    *,
    extra_args: tuple[str, ...] = (),
    popen: Optional[Callable[..., Any]] = None,
) -> dict[str, Any]:
    """Start Steam with ``-offlinemode`` detached from this process."""
    return launch_steam(steam_root, offline=True, extra_args=extra_args, popen=popen)


def wait_for_steam_started(
    *,
    timeout: float = 30.0,
    poll_interval: float = 0.5,
    is_running: Optional[Callable[[], bool]] = None,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], float] = time.monotonic,
) -> bool:
    """Wait until the Steam process is visible again after launch."""
    checker = is_running or is_steam_running
    started = now()
    while True:
        if checker():
            return True
        if now() - started >= timeout:
            return False
        sleep(poll_interval)
