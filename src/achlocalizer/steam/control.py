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
    "restore_loginusers_backup",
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


def _parse_loginusers_text(text: str) -> dict[str, Any]:
    """Parse loginusers.vdf into a small span-aware AST (quoted VDF)."""
    tokens: list[dict[str, Any]] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if ch in "{}":
            tokens.append({"type": ch, "value": ch, "start": i, "end": i + 1})
            i += 1
            continue
        if ch == '"':
            start = i
            i += 1
            buf: list[str] = []
            closed = False
            while i < n:
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt in ('"', "\\"):
                        buf.append(nxt)
                    else:
                        buf.append(c + nxt)
                    i += 2
                    continue
                if c == '"':
                    i += 1
                    closed = True
                    break
                buf.append(c)
                i += 1
            if not closed:
                raise SteamControlError("Незакрытая кавычка в loginusers.vdf")
            tokens.append({"type": "str", "value": "".join(buf), "start": start, "end": i})
            continue
        raise SteamControlError(f"Неожиданный символ в loginusers.vdf на позиции {i}: {ch!r}")

    pos = 0

    def parse_object() -> dict[str, Any]:
        nonlocal pos
        open_tok = tokens[pos]
        pos += 1
        entries: list[dict[str, Any]] = []
        while pos < len(tokens):
            tok = tokens[pos]
            if tok["type"] == "}":
                close_tok = tok
                pos += 1
                return {"entries": entries, "open": open_tok, "close": close_tok}
            if tok["type"] == "{":
                child = parse_object()
                entries.append({"key": "", "key_token": None, "value": child, "value_token": None})
                continue
            if tok["type"] != "str":
                raise SteamControlError("Ожидался ключ loginusers.vdf")
            key_tok = tok
            pos += 1
            if pos >= len(tokens):
                raise SteamControlError(f"Ключ {key_tok['value']!r} без значения в loginusers.vdf")
            val_tok = tokens[pos]
            if val_tok["type"] == "{":
                child = parse_object()
                entries.append({"key": key_tok["value"], "key_token": key_tok, "value": child, "value_token": None})
            elif val_tok["type"] == "str":
                pos += 1
                entries.append({"key": key_tok["value"], "key_token": key_tok, "value": val_tok["value"], "value_token": val_tok})
            else:
                raise SteamControlError(f"Некорректное значение ключа {key_tok['value']!r} в loginusers.vdf")
        raise SteamControlError("Незакрытая фигурная скобка в loginusers.vdf")

    if not tokens or tokens[0]["type"] != "str":
        raise SteamControlError("loginusers.vdf не начинается с корневого ключа")
    root_key = tokens[0]["value"]
    pos = 1
    if pos >= len(tokens) or tokens[pos]["type"] != "{":
        raise SteamControlError("loginusers.vdf: ожидался объект после корневого ключа")
    root_obj = parse_object()
    if pos != len(tokens):
        raise SteamControlError("loginusers.vdf: лишние токены после корневого объекта")
    if root_key.lower() != "users":
        raise SteamControlError(f"loginusers.vdf: неожиданный корневой ключ {root_key!r}")
    fields_holder = None
    for entry in root_obj["entries"]:
        if entry["key"].lower() == "users" and isinstance(entry["value"], dict):
            fields_holder = entry["value"]
            break
    if fields_holder is None:
        fields_holder = root_obj
    accounts: list[dict[str, Any]] = []
    for entry in fields_holder["entries"]:
        if not isinstance(entry["value"], dict):
            continue
        obj = entry["value"]
        inner = None
        for child in obj["entries"]:
            if isinstance(child["value"], dict):
                inner = child["value"]
                break
        fields: dict[str, list[dict[str, Any]]] = {}
        target = inner if inner is not None else obj
        for f in target["entries"]:
            if isinstance(f["value"], str) and f["key"]:
                fields.setdefault(f["key"].lower(), []).append(f)
        accounts.append(
            {
                "steam_id": entry["key"],
                "object": obj,
                "fields_obj": target,
                "fields": fields,
            }
        )
    return {"text": text, "root": root_obj, "accounts": accounts}


def _account_snapshot(accounts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    snap = []
    for acc in accounts:
        snap.append(
            {
                "steam_id": acc["steam_id"],
                "fields": {k: [v["value"] for v in items] for k, items in acc["fields"].items()},
            }
        )
    return snap


def _select_loginuser(accounts: list[dict[str, Any]], account: Optional[str]) -> tuple[Optional[dict[str, Any]], str]:
    if not accounts:
        return None, "В loginusers.vdf не найдено ни одного аккаунта"
    if account:
        wanted = str(account).strip()
        if not wanted:
            return None, "Пустой идентификатор аккаунта"
        matches = []
        for acc in accounts:
            names = [acc["steam_id"]]
            for key in ("accountname", "personaname"):
                names.extend(str(v["value"]).strip() for v in acc["fields"].get(key, []))
            if any(n == wanted for n in names) or any(n.lower() == wanted.lower() for n in names):
                matches.append(acc)
        if not matches:
            return None, f"Аккаунт {wanted!r} не найден в loginusers.vdf"
        if len(matches) > 1:
            return None, f"Аккаунт {wanted!r} соответствует нескольким записям loginusers.vdf"
        return matches[0], ""
    recent = [acc for acc in accounts if any(str(v["value"]).strip() == "1" for v in acc["fields"].get("mostrecent", []))]
    if len(recent) == 1:
        return recent[0], ""
    if len(accounts) == 1:
        return accounts[0], ""
    if len(recent) > 1:
        return None, "В loginusers.vdf несколько аккаунтов с MostRecent=1 — выберите аккаунт явно (--account)"
    return None, (
        "В loginusers.vdf несколько аккаунтов без однозначного MostRecent=1 — "
        "выберите аккаунт явно (--account)"
    )


def set_steam_offline_preference(
    steam_root: Optional[str],
    enabled: bool = True,
    *,
    account: Optional[str] = None,
    backup_root: Optional[str] = None,
    timestamp: Optional[str] = None,
) -> dict[str, Any]:
    """Set offline preference only for the selected/active Steam account.

    loginusers.vdf is parsed as VDF; the account is resolved explicitly via
    ``account`` (SteamID64, AccountName or PersonaName) or unambiguously by
    ``MostRecent = 1`` / a single account.  All other accounts and unknown
    fields are left byte-for-byte untouched.  A raw backup is written before
    modification, the file is written atomically and verified by re-parsing;
    on verification failure the original bytes are restored immediately.
    """
    report: dict[str, Any] = {
        "ok": False,
        "file": "",
        "value": "1" if enabled else "0",
        "changed": 0,
        "fields": 0,
        "account": "",
        "account_name": "",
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
        parsed = _parse_loginusers_text(text)
    except (OSError, UnicodeDecodeError, SteamControlError) as exc:
        report["error"] = f"Не удалось разобрать {path}: {exc}"
        return report
    chosen, error = _select_loginuser(parsed["accounts"], account)
    if chosen is None:
        report["error"] = error
        return report
    report["account"] = chosen["steam_id"]
    report["account_name"] = next(
        (str(v["value"]) for v in chosen["fields"].get("accountname", [])), ""
    )
    before_snapshot = _account_snapshot(parsed["accounts"])
    value = "1" if enabled else "0"
    wanted = {"wantsofflinemode": value, "skipofflinemodewarning": value}
    edits: list[tuple[int, int, str]] = []
    for key, desired in wanted.items():
        entries = chosen["fields"].get(key, [])
        if entries:
            tok = entries[0]["value_token"]
            if tok["value"] != desired:
                edits.append((tok["start"], tok["end"], '"' + desired + '"'))
        else:
            # insert missing fields into the selected account only
            newline = "\r\n" if "\r\n" in text else "\n"
            anchor = chosen["fields"].get("rememberpassword", [])
            if anchor:
                tok = anchor[0]["value_token"]
                nl = text.find("\n", tok["end"])
                insert_at = len(text) if nl < 0 else nl + 1
                line_start = text.rfind("\n", 0, anchor[0]["key_token"]["start"]) + 1
                indent = text[line_start:anchor[0]["key_token"]["start"]]
            else:
                fields_obj = chosen["fields_obj"]
                base_indent = ""
                if fields_obj["close"]["start"] > 0:
                    line_start = text.rfind("\n", 0, fields_obj["close"]["start"]) + 1
                    base_indent = text[line_start:fields_obj["close"]["start"]]
                indent = (base_indent if base_indent.strip() == "" else "\t\t\t") + "\t"
                if fields_obj["entries"]:
                    first = fields_obj["entries"][0]
                    key_tok = first.get("key_token")
                    if key_tok is not None:
                        ls = text.rfind("\n", 0, key_tok["start"]) + 1
                        indent = text[ls:key_tok["start"]]
                        insert_at = ls
                    else:
                        insert_at = fields_obj["open"]["end"]
                else:
                    insert_at = fields_obj["open"]["end"]
                edits.append((insert_at, insert_at, newline))
                insert_at += len(newline)
            canonical = "WantsOfflineMode" if key == "wantsofflinemode" else "SkipOfflineModeWarning"
            insert_text = f'{indent}"{canonical}"\t\t"{value}"{newline}'
            edits.append((insert_at, insert_at, insert_text))
    report["fields"] = 2
    if not edits:
        report["ok"] = True
        report["changed"] = 0
        return report
    new_text = text
    for start, end, replacement in sorted(edits, key=lambda item: item[0], reverse=True):
        new_text = new_text[:start] + replacement + new_text[end:]
    if new_text == text:
        report["ok"] = True
        report["changed"] = 0
        return report
    # verify before writing
    try:
        after_parse = _parse_loginusers_text(new_text)
        after_chosen, after_err = _select_loginuser(after_parse["accounts"], chosen["steam_id"])
        if after_chosen is None:
            raise SteamControlError(after_err or "выбранный аккаунт пропал после правки")
        for key, desired in wanted.items():
            vals = [str(v["value"]) for v in after_chosen["fields"].get(key, [])]
            if not vals or vals[0] != desired:
                raise SteamControlError(f"поле {key} не приняло значение {desired}")
        after_snapshot = _account_snapshot(after_parse["accounts"])
        for old_acc, new_acc in zip(before_snapshot, after_snapshot):
            if old_acc["steam_id"] != new_acc["steam_id"]:
                raise SteamControlError("изменился список аккаунтов loginusers.vdf")
            if old_acc["steam_id"] == chosen["steam_id"]:
                continue
            if old_acc["fields"] != new_acc["fields"]:
                raise SteamControlError("изменились поля чужого аккаунта loginusers.vdf")
    except (SteamControlError, KeyError) as exc:
        report["error"] = f"Проверка loginusers.vdf после правки не прошла: {exc}"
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
            fh.flush()
            os.fsync(fh.fileno())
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
    # verify from disk; restore original bytes on any mismatch
    try:
        with open(path, "rb") as fh:
            written = fh.read()
        if written != new_text.encode("utf-8"):
            raise SteamControlError("файл после записи отличается от ожидаемого")
        verify_parsed = _parse_loginusers_text(written.decode("utf-8"))
        verify_acc, verify_err = _select_loginuser(verify_parsed["accounts"], chosen["steam_id"])
        if verify_acc is None:
            raise SteamControlError(verify_err or "аккаунт не найден после записи")
        for key, desired in wanted.items():
            vals = [str(v["value"]) for v in verify_acc["fields"].get(key, [])]
            if not vals or vals[0] != desired:
                raise SteamControlError(f"поле {key} не сохранилось")
    except (OSError, UnicodeDecodeError, SteamControlError) as exc:
        try:
            atomic_write(path, raw)
        except OSError:
            pass
        report["error"] = f"Проверка loginusers.vdf после записи не прошла (оригинал восстановлен): {exc}"
        return report
    report["ok"] = True
    report["changed"] = 2
    return report


def restore_loginusers_backup(steam_root: Optional[str], backup_path: str) -> dict[str, Any]:
    """Restore loginusers.vdf from a raw backup created by set_steam_offline_preference."""
    report: dict[str, Any] = {"ok": False, "file": "", "backup": "", "sha256": "", "error": ""}
    path = loginusers_path(steam_root)
    if not path:
        report["error"] = "Не указана папка Steam"
        return report
    report["file"] = path
    backup_path = os.path.abspath(backup_path)
    report["backup"] = backup_path
    if not os.path.isfile(backup_path):
        report["error"] = f"Резервная копия loginusers.vdf не найдена: {backup_path}"
        return report
    try:
        raw = open(backup_path, "rb").read()
        _parse_loginusers_text(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, SteamControlError) as exc:
        report["error"] = f"Резервная копия loginusers.vdf некорректна: {exc}"
        return report
    try:
        atomic_write(path, raw)
        if open(path, "rb").read() != raw:
            raise OSError("содержимое после записи не совпало с резервной копией")
    except OSError as exc:
        report["error"] = f"Не удалось восстановить loginusers.vdf: {exc}"
        return report
    report["ok"] = True
    report["sha256"] = __import__("hashlib").sha256(raw).hexdigest()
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
