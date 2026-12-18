"""One-command automatic installation of a translated schema into Steam.

The sequence automates everything that is needed for the translation to be
read by Steam and to survive Steam's schema refresh:

1. if Steam is running — close it gracefully (``steam.exe -shutdown``) and
   wait until the process exits; if it does not exit, stop without touching
   the schema;
2. install the translated schema with backup, atomic write and read-back
   verification (:func:`achlocalizer.core.backup.install_schema`);
3. start Steam again with ``-offlinemode`` so it does not download the
   pristine schema from Steam servers;
4. guard the file for ``guard_seconds``: if Steam (or anything else) rewrites
   the schema, re-apply the translation (up to ``reapply_attempts`` times) and
   watch again; finish with an explicit final state.

The module is Qt-free and testable: collaborators are looked up as module
attributes, so tests can monkeypatch them.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Optional

from ..core.backup import install_schema, sha256_bytes, sha256_file
from ..core.processes import is_steam_running
from .control import (
    launch_steam,
    set_steam_offline_preference,
    shutdown_steam,
    wait_for_steam_started,
)

__all__ = ["auto_install", "infer_steam_root", "DEFAULT_GUARD_SECONDS", "DEFAULT_REAPPLY_ATTEMPTS"]

DEFAULT_GUARD_SECONDS = 30.0
DEFAULT_REAPPLY_ATTEMPTS = 3


def infer_steam_root(target_path: str) -> Optional[str]:
    """Derive the Steam root from ``...\\Steam\\appcache\\stats\\UserGameStatsSchema_x.bin``."""
    if not target_path:
        return None
    path = os.path.abspath(target_path)
    parts = path.split(os.sep)
    for index in range(len(parts) - 1, -1, -1):
        if parts[index].lower() == "appcache":
            if index == 0:
                return os.sep
            root = os.sep.join(parts[:index])
            return root or None
    return None


def auto_install(
    built_bytes: bytes,
    target_path: str,
    app_id: str,
    *,
    backup_root: Optional[str] = None,
    steam_root: Optional[str] = None,
    relaunch: bool = True,
    offline: bool = False,
    account: Optional[str] = None,
    guard_seconds: float = DEFAULT_GUARD_SECONDS,
    shutdown_timeout: float = 45.0,
    launch_timeout: float = 30.0,
    reapply_attempts: int = DEFAULT_REAPPLY_ATTEMPTS,
    poll_interval: float = 1.0,
    progress: Optional[Callable[[str], None]] = None,
) -> dict[str, Any]:
    """Close Steam, install the schema, relaunch Steam and guard the file.

    By default Steam is restarted normally (online): the file is protected by
    the observation window and by the persistent guard that re-applies the
    translation whenever Steam overwrites it.  With ``offline=True`` the
    persistent offline preference (``WantsOfflineMode=1`` in
    ``loginusers.vdf``) is enabled and Steam is started with ``-offlinemode``.

    Returns a JSON-friendly report; ``ok`` is True only when the file holds the
    installed translation at the end of the observation window.
    """
    target_path = os.path.abspath(target_path)
    root = os.path.abspath(steam_root) if steam_root else infer_steam_root(target_path)
    report: dict[str, Any] = {
        "ok": False,
        "app_id": str(app_id),
        "target_path": target_path,
        "steam_root": root,
        "was_running": False,
        "steam_closed": None,
        "offline": bool(offline),
        "offline_preference": None,
        "already_installed": False,
        "install": None,
        "relaunch": False,
        "launch": None,
        "steam_started": None,
        "reapplied": 0,
        "guard_events": [],
        "installed_sha256": "",
        "final_sha256": "",
        "final_state": "unknown",
        "steps": [],
        "warnings": [],
        "errors": [],
    }

    def step(message: str) -> None:
        report["steps"].append(message)
        if progress is not None:
            try:
                progress(message)
            except Exception:  # noqa: BLE001 - progress UI must never break install
                pass

    if not os.path.isfile(target_path):
        report["errors"].append(f"Целевой файл схемы не найден: {target_path}")
        return report
    guard_seconds = max(0.0, float(guard_seconds))
    reapply_attempts = max(0, int(reapply_attempts))
    poll_interval = max(0.01, float(poll_interval))

    # 1. Close Steam -----------------------------------------------------
    was_running = bool(is_steam_running())
    report["was_running"] = was_running
    if was_running:
        step("Закрываем Steam (steam.exe -shutdown)…")
        closed = shutdown_steam(
            root, timeout=shutdown_timeout, poll_interval=min(0.5, max(0.05, poll_interval / 2))
        )
        report["steam_closed"] = closed
        if not closed.get("ok"):
            report["errors"].append(
                "Не удалось закрыть Steam: " + str(closed.get("error") or "неизвестная ошибка")
            )
            return report
        step(f"Steam закрыт за {closed.get('waited_seconds', 0)} с; файл схемы ещё не изменялся.")
    else:
        report["steam_closed"] = {"ok": True, "was_running": False}

    # 1b. Optional: make Steam actually start offline.  -offlinemode alone is
    # ignored by current Steam builds; the persistent switch is WantsOfflineMode
    # in config/loginusers.vdf (Steam must be closed, so this is done right here).
    # By default Steam stays online and the guard protects the file instead.
    if offline and root:
        step("Включаем автономный режим Steam в loginusers.vdf (WantsOfflineMode=1, SkipOfflineModeWarning=1)…")
        preference = set_steam_offline_preference(root, True, backup_root=backup_root, account=account)
        report["offline_preference"] = preference
        if not preference.get("ok"):
            report["warnings"].append(
                "Не удалось включить автономный режим в конфигурации Steam: "
                + str(preference.get("error") or "неизвестная ошибка")
                + ". Steam запустится онлайн и может перезаписать схему; сторож попробует применить перевод повторно."
            )
        elif preference.get("changed"):
            step(
                "Автономный режим Steam включён (резервная копия loginusers.vdf: "
                f"{preference.get('backup_path') or '—'}); при следующем запуске Steam будет офлайн, пока вы не выберете «Перейти в онлайн»."
            )
        else:
            step("Автономный режим Steam уже был включён в loginusers.vdf.")
    elif offline and not root:
        report["warnings"].append(
            "Не удалось определить папку Steam — автономный режим в loginusers.vdf не включён."
        )
    elif not offline:
        step("Steam будет запущен в обычном режиме; перевод защищает сторож (офлайн-режим — опция --offline).")

    # 2. Install with backup + verification ------------------------------
    # If the schema already contains exactly this translation (for example it
    # was installed earlier and Steam did not overwrite it yet), do not refuse:
    # the file is already in the desired state, so continue with the offline
    # switch, Steam relaunch and guard.  If Steam overwrites it during the
    # guard window below, the normal install path (with a fresh backup of the
    # overwritten file) re-applies the translation.
    try:
        current_before = sha256_file(target_path)
    except OSError:
        current_before = ""
    built_sha = sha256_bytes(built_bytes)
    already_installed = bool(current_before) and current_before == built_sha
    report["already_installed"] = already_installed
    if already_installed:
        step("Перевод уже находится в схеме — запись не требуется; проверяем и защищаем файл…")
        install_report = {
            "ok": True,
            "skipped": "already_installed",
            "app_id": str(app_id),
            "target_path": target_path,
            "installed_sha256": built_sha,
            "size": len(built_bytes),
            "backup": None,
            "verification": {
                "ok": True,
                "bytes_equal": True,
                "sha256_matches": True,
                "parses": True,
                "app_id": str(app_id),
                "app_id_matches": True,
                "errors": [],
                "diffs": [],
                "expected_changes": 0,
                "verified_changes": 0,
            },
            "restored_from_backup": False,
            "steam_running": was_running,
            "errors": [],
            "warnings": [],
        }
        report["install"] = install_report
        installed_sha = built_sha
        report["installed_sha256"] = installed_sha
        backup_id = ""
        step(f"В схеме уже установлен этот перевод (SHA-256 {installed_sha[:12]}…).")
    else:
        step("Устанавливаем перевод: резервная копия → атомарная запись → проверка перечитыванием…")
        install_report = install_schema(built_bytes, target_path, app_id, backup_root)
        report["install"] = install_report
        if not install_report.get("ok"):
            report["errors"].extend(install_report.get("errors") or ["установка не выполнена"])
            return report
        installed_sha = str(install_report["installed_sha256"])
        report["installed_sha256"] = installed_sha
        backup_id = str((install_report.get("backup") or {}).get("backup_id", ""))
        step(f"Перевод установлен (SHA-256 {installed_sha[:12]}…, резервная копия {backup_id}).")

    if not relaunch:
        try:
            final_sha = sha256_file(target_path)
        except OSError:
            final_sha = ""
        report["final_sha256"] = final_sha
        report["final_state"] = "installed" if final_sha == installed_sha else "changed"
        report["ok"] = report["final_state"] == "installed"
        if not report["ok"]:
            report["errors"].append("После установки файл схемы не совпадает с установленным переводом.")
        return report

    # 3. Relaunch Steam ---------------------------------------------------
    if offline:
        step("Запускаем Steam в автономном режиме (steam.exe -offlinemode)…")
    else:
        step("Запускаем Steam в обычном режиме (онлайн; перевод защищает сторож)…")
    launch = launch_steam(root, offline=offline)
    report["launch"] = launch
    report["relaunch"] = bool(launch.get("ok"))
    if not launch.get("ok"):
        report["warnings"].append(
            "Steam не удалось запустить автоматически: " + str(launch.get("error") or "неизвестная ошибка")
        )
        started = False
    else:
        started = wait_for_steam_started(
            timeout=launch_timeout, poll_interval=min(0.5, max(0.05, poll_interval / 2))
        )
        report["steam_started"] = started
        if started:
            mode = "в автономном режиме" if offline else "в обычном режиме"
            step(
                f"Steam запущен {mode}; следим за схемой {guard_seconds:.0f} с, "
                "чтобы Steam её не затёр…"
            )
        else:
            report["warnings"].append(
                f"Процесс Steam не появился за {launch_timeout:.0f} с после запуска; проверяем файл схемы."
            )
    if launch.get("ok"):
        deadline = _now() + guard_seconds
    else:
        # Without a launched Steam there is nothing to overwrite the file; do a short sanity check.
        deadline = _now() + min(guard_seconds, 3.0)

    # 4. Guard loop ------------------------------------------------------
    while True:
        try:
            current_sha = sha256_file(target_path)
        except OSError:
            current_sha = ""
        if current_sha != installed_sha:
            if report["reapplied"] >= reapply_attempts:
                report["guard_events"].append(
                    {"event": "overwritten", "sha256": current_sha, "action": "give_up"}
                )
                report["errors"].append(
                    "Схема была перезаписана после установки несколько раз подряд "
                    f"({report['reapplied']} повторных применений). Steam продолжает перезаписывать схему "
                    "(например, при синхронизации в онлайн-режиме). Закройте Steam, запустите установку с "
                    "параметром --offline (или вручную переведите Steam в автономный режим) и повторите."
                )
                report["final_sha256"] = current_sha
                report["final_state"] = "overwritten"
                return report
            step("Steam изменил файл схемы — применяем перевод повторно…")
            again = install_schema(built_bytes, target_path, app_id, backup_root)
            report["reapplied"] += 1
            report["guard_events"].append(
                {
                    "event": "overwritten",
                    "sha256": current_sha,
                    "action": "reapplied",
                    "ok": bool(again.get("ok")),
                    "backup_id": str((again.get("backup") or {}).get("backup_id", "")),
                }
            )
            if not again.get("ok"):
                report["install"] = again
                report["errors"].extend(again.get("errors") or ["повторная установка не выполнена"])
                try:
                    report["final_sha256"] = sha256_file(target_path)
                except OSError:
                    report["final_sha256"] = ""
                report["final_state"] = "overwritten"
                return report
            report["install"] = again
            installed_sha = str(again["installed_sha256"])
            report["installed_sha256"] = installed_sha
            backup_id = str((again.get("backup") or {}).get("backup_id", backup_id))
            step(
                f"Перевод применён повторно (SHA-256 {installed_sha[:12]}…, резервная копия {backup_id}); "
                "продолжаем наблюдение…"
            )
            deadline = _now() + guard_seconds
        if _now() >= deadline:
            break
        remaining = deadline - _now()
        _sleep(min(poll_interval, max(0.01, remaining)))

    # 5. Final state -----------------------------------------------------
    try:
        final_sha = sha256_file(target_path)
    except OSError:
        final_sha = ""
    report["final_sha256"] = final_sha
    if final_sha == installed_sha:
        report["final_state"] = "installed"
        report["ok"] = True
        if report["reapplied"]:
            report["warnings"].append(
                "Steam перезаписывал схему после запуска, и перевод был применён повторно "
                f"({report['reapplied']} раз(а)). Если в окне достижения всё ещё английский текст, "
                "запустите установку с --offline (или переведите Steam в автономный режим вручную) и повторите."
            )
        else:
            step("Готово: перевод на месте, Steam не затёр схему.")
    else:
        report["final_state"] = "overwritten"
        report["errors"].append(
            "После завершения наблюдения файл схемы отличается от установленного перевода "
            "(Steam перезаписал его)."
        )
    return report


def _now() -> float:
    return time.monotonic()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)
