"""Persistent translation guard ("Хранитель переводов") and forced offline mode.

Two jobs, both optional and controlled by the user:

1. **Keep every registered translation installed.**  Each successful install
   can store the built schema in ``%LOCALAPPDATA%\\AchLocalizer\\
   installed\\<App ID>\\`` (with a small ``meta.json``).  The guard periodically
   compares the live ``appcache\\stats\\UserGameStatsSchema_<App ID>.bin`` with
   the registered bytes and restores them atomically when Steam (or anything
   else) overwrites the file.
2. **Force offline mode at every Steam restart.**  Steam ignores the
   ``-offlinemode`` command-line flag on its own — the real switch is
   ``WantsOfflineMode=1`` in ``config\\loginusers.vdf``.  While Steam is not
   running, the guard checks that file and sets ``WantsOfflineMode=1`` /
   ``SkipOfflineModeWarning=1`` again (with a backup of ``loginusers.vdf``), so
   every new Steam start is offline even if the user chose «Перейти в онлайн»
   during the previous session.  While Steam is running the guard never edits
   the file (Steam would overwrite it on exit).

The guard is a normal user-level process.  It can run once (``guard --once``),
as a loop (``guard``), or be auto-started at Windows logon via the
``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`` registry value
(``guard --install-autostart``).  A frozen windowed ``AchLocalizer-Guard.exe``
(``scripts/guard_entry.py``) is built for silent autostart.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterable, Optional

from ..core.backup import atomic_write, default_backup_root, sha256_bytes, sha256_file
from ..core.processes import is_steam_running
from . import control
from .autoinstall import infer_steam_root

__all__ = [
    "InstalledTranslation",
    "default_installed_root",
    "default_guard_log",
    "register_installed",
    "unregister_installed",
    "list_installed",
    "guard_pass",
    "run_guard",
    "autostart_command",
    "install_autostart",
    "remove_autostart",
    "autostart_status",
    "main",
    "RUN_KEY_PATH",
    "RUN_VALUE_NAME",
]

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "AchLocalizer Guard"


def default_installed_root() -> str:
    env = os.environ.get("ACHLOC_INSTALLED_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AchLocalizer", "installed")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "achlocalizer", "installed")


def default_guard_log() -> str:
    env = os.environ.get("ACHLOC_GUARD_LOG")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    return os.path.join(os.path.dirname(default_installed_root()), "guard.log")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class InstalledTranslation:
    app_id: str
    target_path: str
    built_path: str
    sha256: str
    size: int
    registered_at: str = ""
    source: str = ""
    store_dir: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "target_path": self.target_path,
            "built_path": self.built_path,
            "sha256": self.sha256,
            "size": self.size,
            "registered_at": self.registered_at,
            "source": self.source,
        }


# ======================================================================
# installed translations store
# ======================================================================
def _store_root(store_root: Optional[str]) -> str:
    return os.path.abspath(store_root or default_installed_root())


def register_installed(
    app_id: str,
    built_bytes: bytes,
    target_path: str,
    *,
    store_root: Optional[str] = None,
    source: str = "",
) -> dict[str, Any]:
    """Remember ``built_bytes`` as the desired translation for ``app_id``."""
    app_id = str(app_id or "").strip()
    if not app_id.isdigit():
        raise ValueError(f"Некорректный App ID для хранителя: {app_id!r}")
    if not built_bytes:
        raise ValueError("Пустые данные перевода")
    root = _store_root(store_root)
    directory = os.path.join(root, app_id)
    os.makedirs(directory, exist_ok=True)
    built_path = os.path.join(directory, f"UserGameStatsSchema_{app_id}.bin")
    atomic_write(built_path, built_bytes)
    meta = {
        "app_id": app_id,
        "target_path": os.path.abspath(target_path),
        "schema_filename": os.path.basename(target_path),
        "sha256": sha256_bytes(built_bytes),
        "size": len(built_bytes),
        "registered_at": _now_iso(),
        "source": source or "",
    }
    meta_path = os.path.join(directory, "meta.json")
    atomic_write(meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return meta


def unregister_installed(app_id: str, *, store_root: Optional[str] = None) -> bool:
    app_id = str(app_id or "").strip()
    directory = os.path.join(_store_root(store_root), app_id)
    if os.path.isdir(directory):
        shutil.rmtree(directory, ignore_errors=True)
        return True
    return False


def list_installed(store_root: Optional[str] = None) -> list[InstalledTranslation]:
    root = _store_root(store_root)
    if not os.path.isdir(root):
        return []
    result: list[InstalledTranslation] = []
    for name in sorted(os.listdir(root)):
        directory = os.path.join(root, name)
        meta_path = os.path.join(directory, "meta.json")
        if not os.path.isdir(directory) or not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(meta, dict):
            continue
        app_id = str(meta.get("app_id") or name)
        built_path = os.path.join(directory, f"UserGameStatsSchema_{app_id}.bin")
        if not os.path.isfile(built_path):
            continue
        result.append(
            InstalledTranslation(
                app_id=app_id,
                target_path=str(meta.get("target_path") or ""),
                built_path=built_path,
                sha256=str(meta.get("sha256") or ""),
                size=int(meta.get("size") or 0),
                registered_at=str(meta.get("registered_at") or ""),
                source=str(meta.get("source") or ""),
                store_dir=directory,
            )
        )
    return result


def _load_built(entry: InstalledTranslation) -> Optional[bytes]:
    try:
        with open(entry.built_path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    if entry.sha256 and sha256_bytes(data) != entry.sha256:
        return None
    return data


def _steam_roots_for_guard(
    entries: Iterable[InstalledTranslation], steam_root: Optional[str]
) -> list[str]:
    roots: list[str] = []
    seen: set[str] = set()

    def add(root: Optional[str]) -> None:
        if not root:
            return
        norm = os.path.normcase(os.path.abspath(root))
        if norm not in seen:
            seen.add(norm)
            roots.append(os.path.abspath(root))

    add(steam_root)
    if not roots:
        for entry in entries:
            add(infer_steam_root(entry.target_path))
    if not roots:
        try:
            from .discovery import SteamDiscovery

            discovery = SteamDiscovery()
            for root in discovery.steam_roots:
                add(root)
        except Exception:  # noqa: BLE001 - guard must work even without registry access
            pass
    return roots


def _resolve_target(entry: InstalledTranslation, steam_roots: list[str]) -> Optional[str]:
    if entry.target_path and os.path.isfile(entry.target_path):
        return entry.target_path
    for root in steam_roots:
        candidate = os.path.join(root, "appcache", "stats", f"UserGameStatsSchema_{entry.app_id}.bin")
        if os.path.isfile(candidate):
            return candidate
    return entry.target_path or None


# ======================================================================
# one guard pass and loop
# ======================================================================
def _append_log(result: dict[str, Any], *, log_path: Optional[str] = None) -> None:
    if not result.get("events") and not result.get("errors") and not result.get("offline_enforced"):
        return
    path = os.path.abspath(log_path or default_guard_log())
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.isfile(path) and os.path.getsize(path) > 1_000_000:
            previous = path + ".1"
            try:
                if os.path.exists(previous):
                    os.unlink(previous)
                os.replace(path, previous)
            except OSError:
                pass
        lines = [f"[{result.get('timestamp', _now_iso())}] pass: restored={result.get('restored', 0)} "
                 f"offline_enforced={result.get('offline_enforced', False)} steam_running={result.get('steam_running')}"]
        for event in result.get("events", []):
            lines.append("  event: " + json.dumps(event, ensure_ascii=False))
        for error in result.get("errors", []):
            lines.append("  error: " + str(error))
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        pass


def guard_pass(
    *,
    store_root: Optional[str] = None,
    backup_root: Optional[str] = None,
    force_offline: bool = False,
    steam_root: Optional[str] = None,
    write_log: bool = True,
) -> dict[str, Any]:
    """Run one guard cycle: enforce offline preference + restore translations."""
    entries = list_installed(store_root)
    steam_roots = _steam_roots_for_guard(entries, steam_root)
    running = bool(is_steam_running())
    events: list[dict[str, Any]] = []
    errors: list[str] = []
    offline_enforced = False

    # 1. Force offline mode for the next Steam start (never touch loginusers
    #    while Steam is running — Steam owns the file and rewrites it on exit).
    if force_offline and not running:
        for root in steam_roots:
            path = control.loginusers_path(root)
            if not path or not os.path.isfile(path):
                continue
            preference = control.set_steam_offline_preference(root, True, backup_root=backup_root)
            if not preference.get("ok"):
                errors.append(
                    f"Не удалось включить автономный режим Steam ({root}): {preference.get('error')}"
                )
                continue
            if preference.get("changed"):
                offline_enforced = True
                events.append(
                    {
                        "type": "offline_forced",
                        "steam_root": root,
                        "changed": preference.get("changed"),
                        "backup_path": preference.get("backup_path", ""),
                    }
                )

    # 2. Restore every registered translation that was overwritten.
    restored = 0
    for entry in entries:
        target = _resolve_target(entry, steam_roots)
        if not target or not os.path.isfile(target):
            events.append({"type": "missing_target", "app_id": entry.app_id, "target": target or ""})
            continue
        try:
            current = sha256_file(target)
        except OSError as exc:
            errors.append(f"App ID {entry.app_id}: не удалось прочитать {target}: {exc}")
            continue
        if entry.sha256 and current == entry.sha256:
            continue
        built = _load_built(entry)
        if built is None:
            errors.append(
                f"App ID {entry.app_id}: сохранённый перевод повреждён или отсутствует ({entry.built_path})"
            )
            continue
        try:
            atomic_write(target, built)
            after = sha256_file(target)
            if after != entry.sha256:
                raise OSError("контрольная сумма после записи не совпала")
            restored += 1
            events.append(
                {
                    "type": "restored",
                    "app_id": entry.app_id,
                    "target": target,
                    "previous_sha256": current,
                    "sha256": after,
                }
            )
        except OSError as exc:
            errors.append(f"App ID {entry.app_id}: не удалось восстановить перевод в {target}: {exc}")

    result: dict[str, Any] = {
        "ok": not errors,
        "timestamp": _now_iso(),
        "checked": len(entries),
        "restored": restored,
        "offline_enforced": offline_enforced,
        "steam_running": running,
        "force_offline": bool(force_offline),
        "steam_roots": steam_roots,
        "events": events,
        "errors": errors,
    }
    if write_log:
        _append_log(result)
    return result


def run_guard(
    *,
    once: bool = False,
    max_cycles: Optional[int] = None,
    interval: float = 2.0,
    force_offline: bool = False,
    store_root: Optional[str] = None,
    backup_root: Optional[str] = None,
    steam_root: Optional[str] = None,
    on_cycle: Optional[Callable[[dict[str, Any]], None]] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Run one pass (``once=True``) or the guard loop.

    Returns the last pass result with aggregate counters ``cycles``,
    ``restored_total``, ``offline_enforced_total`` and ``errors_total``.
    """
    interval = max(0.2, float(interval))
    cycles = 0
    restored_total = 0
    offline_total = 0
    errors_total = 0
    last: dict[str, Any] = {}
    try:
        while True:
            last = guard_pass(
                store_root=store_root,
                backup_root=backup_root,
                force_offline=force_offline,
                steam_root=steam_root,
            )
            cycles += 1
            restored_total += int(last.get("restored", 0))
            offline_total += 1 if last.get("offline_enforced") else 0
            errors_total += len(last.get("errors", []))
            if on_cycle is not None:
                try:
                    on_cycle(last)
                except Exception:  # noqa: BLE001 - observer must not break the guard
                    pass
            if once or (max_cycles is not None and cycles >= max_cycles):
                break
            sleep(interval)
    except KeyboardInterrupt:
        pass
    summary = dict(last)
    summary.update(
        {
            "cycles": cycles,
            "restored_total": restored_total,
            "offline_enforced_total": offline_total,
            "errors_total": errors_total,
        }
    )
    return summary


# ======================================================================
# Windows autostart (HKCU Run)
# ======================================================================
def autostart_command(*, force_offline: bool = False) -> list[str]:
    """Command line that starts the guard (hidden where possible)."""
    flag = "--force-offline" if force_offline else "--no-force-offline"
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates = [
            os.path.join(exe_dir, "AchLocalizer-Guard.exe"),
            os.path.join(os.path.dirname(exe_dir), "AchLocalizer-Guard", "AchLocalizer-Guard.exe"),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                return [candidate, flag]
        return [os.path.abspath(sys.executable), "guard", flag]
    python = os.path.abspath(sys.executable)
    if os.name == "nt":
        pythonw = os.path.join(os.path.dirname(python), "pythonw.exe")
        runner = pythonw if os.path.isfile(pythonw) else python
    else:
        runner = python
    return [runner, "-m", "achlocalizer.cli", "guard", flag]


def install_autostart(
    *,
    force_offline: bool = False,
    command: Optional[list[str]] = None,
    run_key: str = RUN_KEY_PATH,
    value_name: str = RUN_VALUE_NAME,
) -> dict[str, Any]:
    report: dict[str, Any] = {"ok": False, "command": "", "value_name": value_name, "error": ""}
    if os.name != "nt":
        report["error"] = "Автозапуск хранителя поддерживается только в Windows"
        return report
    cmd = list(command) if command else autostart_command(force_offline=force_offline)
    cmdline = subprocess.list2cmdline(cmd)
    report["command"] = cmdline
    try:
        import winreg  # type: ignore

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, run_key) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmdline)
    except OSError as exc:
        report["error"] = f"Не удалось записать автозапуск в реестр: {exc}"
        return report
    report["ok"] = True
    return report


def remove_autostart(*, run_key: str = RUN_KEY_PATH, value_name: str = RUN_VALUE_NAME) -> dict[str, Any]:
    report: dict[str, Any] = {"ok": False, "removed": False, "value_name": value_name, "error": ""}
    if os.name != "nt":
        report["error"] = "Автозапуск хранителя поддерживается только в Windows"
        return report
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, value_name)
        report["removed"] = True
        report["ok"] = True
    except FileNotFoundError:
        report["ok"] = True
    except OSError as exc:
        report["error"] = f"Не удалось удалить автозапуск из реестра: {exc}"
    return report


def autostart_status(*, run_key: str = RUN_KEY_PATH, value_name: str = RUN_VALUE_NAME) -> dict[str, Any]:
    report: dict[str, Any] = {"registered": False, "command": "", "value_name": value_name, "supported": os.name == "nt"}
    if os.name != "nt":
        return report
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, value_name)
        report["registered"] = True
        report["command"] = str(value)
    except OSError:
        pass
    return report


def main(argv: Optional[list[str]] = None) -> int:
    """Entry point for the frozen windowed guard executable (silent loop)."""
    args = list(argv if argv is not None else sys.argv[1:])
    force_offline = False
    once = False
    interval = 2.0
    steam_root: Optional[str] = None
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--once":
            once = True
        elif arg == "--no-force-offline":
            force_offline = False
        elif arg == "--force-offline":
            force_offline = True
        elif arg == "--interval" and index + 1 < len(args):
            index += 1
            try:
                interval = float(args[index])
            except ValueError:
                pass
        elif arg == "--steam" and index + 1 < len(args):
            index += 1
            steam_root = args[index]
        index += 1
    result = run_guard(once=once, interval=interval, force_offline=force_offline, steam_root=steam_root)
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
