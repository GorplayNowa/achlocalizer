"""Backup, verified install and restore of Steam schema files.

Every modification of a real ``UserGameStatsSchema_<app>.bin`` goes through
this module:

1. the original bytes are copied into a timestamped backup folder and the
   copy is hash-verified;
2. the new bytes are written atomically (temp file + ``os.replace``) only if
   the target still equals the bytes that were backed up;
3. the installed file is re-read and verified (hash, parseability, App ID);
4. if verification fails, the original is restored automatically;
5. any backup can be restored later with one command.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from .kv import KVParseError, parse_kv_binary
from .processes import is_steam_running
from .schema import SteamSchema

__all__ = [
    "TOOL_NAME",
    "TOOL_VERSION",
    "BackupError",
    "BackupRecord",
    "default_backup_root",
    "sha256_bytes",
    "sha256_file",
    "atomic_write",
    "create_backup",
    "list_backups",
    "annotate_current_file_states",
    "get_backup",
    "install_schema",
    "restore_backup",
]

TOOL_NAME = "achlocalizer"
TOOL_VERSION = "1.0.0"


class BackupError(RuntimeError):
    """Raised for invalid backup/install requests."""


def default_backup_root() -> str:
    env = os.environ.get("ACHLOC_BACKUP_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AchLocalizer", "backups")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "achlocalizer", "backups")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def atomic_write(path: str, data: bytes) -> None:
    """Write ``data`` to ``path`` atomically (temp file in the same folder)."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class BackupRecord:
    backup_id: str
    app_id: str
    created: str
    original_path: str
    backup_path: str
    sha256: str
    size: int
    schema_filename: str = ""
    installed_sha256: str = ""
    installed_at: str = ""
    restored_at: str = ""
    status: str = "backed_up"
    tool: str = TOOL_NAME
    tool_version: str = TOOL_VERSION
    backup_dir: str = field(default="", repr=False)

    @property
    def metadata_path(self) -> str:
        return os.path.join(os.path.dirname(self.backup_path), "manifest.json")

    def to_dict(self) -> dict[str, Any]:
        d = {
            "backup_id": self.backup_id,
            "app_id": self.app_id,
            "created": self.created,
            "original_path": self.original_path,
            "backup_path": self.backup_path,
            "schema_filename": self.schema_filename,
            "sha256": self.sha256,
            "size": self.size,
            "installed_sha256": self.installed_sha256,
            "installed_at": self.installed_at,
            "restored_at": self.restored_at,
            "status": self.status,
            "tool": self.tool,
            "tool_version": self.tool_version,
            "backup_file_exists": os.path.isfile(self.backup_path),
        }
        # Diagnostic: what is currently at the original path?  This makes it
        # easy to notice that Steam rewrote the cache back to the original.
        d["current_file_sha256"] = ""
        d["current_file_state"] = "unknown"
        try:
            if self.original_path and os.path.isfile(self.original_path):
                current_sha = sha256_file(self.original_path)
                d["current_file_sha256"] = current_sha
                if self.installed_sha256 and current_sha == self.installed_sha256:
                    d["current_file_state"] = "installed"
                elif current_sha == self.sha256:
                    d["current_file_state"] = "original"
                else:
                    d["current_file_state"] = "changed"
            elif self.original_path:
                d["current_file_state"] = "missing"
        except OSError:
            pass
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any], backup_dir: str = "") -> "BackupRecord":
        return cls(
            backup_id=str(data.get("backup_id", "")),
            app_id=str(data.get("app_id", "")),
            created=str(data.get("created", "")),
            original_path=str(data.get("original_path", "")),
            backup_path=str(data.get("backup_path", "")),
            sha256=str(data.get("sha256", "")),
            size=int(data.get("size", 0) or 0),
            schema_filename=str(data.get("schema_filename", "")),
            installed_sha256=str(data.get("installed_sha256", "")),
            installed_at=str(data.get("installed_at", "")),
            restored_at=str(data.get("restored_at", "")),
            status=str(data.get("status", "backed_up")),
            tool=str(data.get("tool", TOOL_NAME)),
            tool_version=str(data.get("tool_version", TOOL_VERSION)),
            backup_dir=backup_dir,
        )


def _write_manifest(record: BackupRecord) -> None:
    payload = record.to_dict()
    payload.pop("backup_file_exists", None)
    payload.pop("current_file_sha256", None)
    payload.pop("current_file_state", None)
    directory = os.path.dirname(record.metadata_path)
    os.makedirs(directory, exist_ok=True)
    tmp = record.metadata_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, record.metadata_path)


def _new_backup_id(app_id: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{app_id}-{stamp}-{uuid.uuid4().hex[:6]}"


def create_backup(
    original_path: str,
    app_id: str,
    backup_root: Optional[str] = None,
    *,
    original_bytes: Optional[bytes] = None,
) -> BackupRecord:
    """Copy the original schema into a new backup folder and verify the copy."""
    original_path = os.path.abspath(original_path)
    if not os.path.isfile(original_path):
        raise BackupError(f"Исходный файл не найден: {original_path}")
    if original_bytes is None:
        with open(original_path, "rb") as fh:
            original_bytes = fh.read()
    root = os.path.abspath(backup_root or default_backup_root())
    app_id = str(app_id or "unknown")
    backup_id = _new_backup_id(app_id)
    record_dir = os.path.join(root, app_id, backup_id)
    os.makedirs(record_dir, exist_ok=False)
    schema_filename = os.path.basename(original_path)
    backup_path = os.path.join(record_dir, schema_filename)
    try:
        with open(backup_path, "wb") as fh:
            fh.write(original_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        digest = sha256_bytes(original_bytes)
        # Verify the backup by reading it back from disk.
        with open(backup_path, "rb") as fh:
            if sha256_bytes(fh.read()) != digest:
                raise BackupError("Резервная копия повреждена при записи (несовпадение SHA-256)")
    except BaseException:
        # Do not leave a half-made backup behind.
        try:
            for name in os.listdir(record_dir):
                os.unlink(os.path.join(record_dir, name))
            os.rmdir(record_dir)
        except OSError:
            pass
        raise
    record = BackupRecord(
        backup_id=backup_id,
        app_id=app_id,
        created=_now_iso(),
        original_path=original_path,
        backup_path=backup_path,
        sha256=digest,
        size=len(original_bytes),
        schema_filename=schema_filename,
        backup_dir=record_dir,
    )
    _write_manifest(record)
    return record


def _load_manifest(manifest_path: str) -> Optional[BackupRecord]:
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        record_dir = os.path.dirname(manifest_path)
        rec = BackupRecord.from_dict(data, backup_dir=record_dir)
        if not rec.backup_path:
            rec.backup_path = os.path.join(record_dir, rec.schema_filename)
        return rec
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None


def list_backups(backup_root: Optional[str] = None, app_id: Optional[str] = None) -> list[BackupRecord]:
    """List backup records, newest first."""
    root = os.path.abspath(backup_root or default_backup_root())
    if not os.path.isdir(root):
        return []
    records: list[BackupRecord] = []
    app_dirs = [os.path.join(root, str(app_id))] if app_id else [
        os.path.join(root, name) for name in os.listdir(root) if os.path.isdir(os.path.join(root, name))
    ]
    for app_dir in app_dirs:
        if not os.path.isdir(app_dir):
            continue
        for entry in os.listdir(app_dir):
            manifest = os.path.join(app_dir, entry, "manifest.json")
            if os.path.isfile(manifest):
                rec = _load_manifest(manifest)
                if rec is not None:
                    records.append(rec)
    records.sort(key=lambda r: (r.created, r.backup_id), reverse=True)
    return records


def annotate_current_file_states(records: list[BackupRecord]) -> list[dict[str, Any]]:
    """Return ``to_dict()`` for each record with a smarter current-file diagnosis.

    When a file is backed up repeatedly (for example the user installed twice),
    the current file may match an *earlier* backup rather than the hash stored
    in the newest record's manifest.  If the current SHA-256 equals any backup
    copy of the same App ID, the state is reported as ``original`` (the file
    holds a backed-up version, typically the pristine original that Steam
    restored), not as ``changed``.
    """
    dicts = [record.to_dict() for record in records]
    known_hashes = {record.sha256 for record in records if record.sha256}
    for record, data in zip(records, dicts):
        current_sha = data.get("current_file_sha256") or ""
        if data.get("current_file_state") == "changed" and current_sha in known_hashes:
            data["current_file_state"] = "original"
    return dicts


def get_backup(
    backup_id: str,
    backup_root: Optional[str] = None,
    app_id: Optional[str] = None,
) -> BackupRecord:
    matches = [r for r in list_backups(backup_root, app_id) if r.backup_id == backup_id]
    if not matches:
        raise BackupError(f"Резервная копия с ID {backup_id!r} не найдена")
    return matches[0]


def _manifest_update(record: BackupRecord, **updates: Any) -> None:
    for key, value in updates.items():
        setattr(record, key, value)
    try:
        _write_manifest(record)
    except OSError:
        pass


def _verify_installed(path: str, expected: bytes, app_id: str) -> dict[str, Any]:
    """Re-read an installed/built file and verify it independently."""
    result: dict[str, Any] = {
        "bytes_equal": False,
        "sha256": "",
        "sha256_matches": False,
        "parses": False,
        "app_id": "",
        "app_id_matches": False,
        "achievements": None,
    }
    try:
        with open(path, "rb") as fh:
            actual = fh.read()
    except OSError as exc:
        result["error"] = f"Не удалось перечитать файл: {exc}"
        return result
    result["sha256"] = sha256_bytes(actual)
    result["sha256_matches"] = result["sha256"] == sha256_bytes(expected)
    result["bytes_equal"] = actual == expected
    try:
        kv = parse_kv_binary(actual)
        schema = SteamSchema(kv, path=path)
        result["parses"] = True
        result["app_id"] = schema.app_id
        result["achievements"] = len(schema.achievements)
        result["app_id_matches"] = (not app_id) or (schema.app_id == str(app_id))
    except KVParseError as exc:
        result["error"] = f"Установленный файл не разбирается как бинарная схема: {exc}"
    except Exception as exc:  # noqa: BLE001 - never crash on a user file
        result["error"] = f"Ошибка проверки установленного файла: {exc}"
    return result


def install_schema(
    built_bytes: bytes,
    target_path: str,
    app_id: str,
    backup_root: Optional[str] = None,
) -> dict[str, Any]:
    """Back up ``target_path``, atomically install ``built_bytes`` and verify it.

    Returns a JSON-friendly report.  ``ok`` is True only if the backup was
    created, the file was written and the read-back verification passed.
    """
    target_path = os.path.abspath(target_path)
    report: dict[str, Any] = {
        "ok": False,
        "target_path": target_path,
        "app_id": str(app_id),
        "backup": None,
        "installed_sha256": sha256_bytes(built_bytes),
        "size": len(built_bytes),
        "verification": None,
        "restored_from_backup": False,
        "steam_running": False,
        "errors": [],
        "warnings": [],
    }
    if not os.path.isfile(target_path):
        report["errors"].append(f"Целевой файл схемы не найден: {target_path}")
        return report
    try:
        with open(target_path, "rb") as fh:
            original_bytes = fh.read()
    except OSError as exc:
        report["errors"].append(f"Не удалось прочитать целевой файл: {exc}")
        return report
    if original_bytes == built_bytes:
        report["errors"].append("Собранный файл побайтово совпадает с оригиналом: устанавливать нечего")
        return report
    # Basic sanity checks before touching anything.
    try:
        parse_kv_binary(original_bytes)
    except KVParseError as exc:
        report["errors"].append(
            f"Текущий файл по пути {target_path} не является корректной бинарной схемой ({exc}); установка отменена"
        )
        return report
    try:
        # Detect the App ID from the document itself (root key), not from the file name.
        built_schema = SteamSchema(parse_kv_binary(built_bytes))
    except KVParseError as exc:
        report["errors"].append(f"Собранные данные не являются корректной бинарной схемой: {exc}")
        return report
    if str(app_id) and built_schema.app_id and str(app_id) != str(built_schema.app_id):
        report["errors"].append(
            f"App ID собранной схемы ({built_schema.app_id}) не совпадает с ожидаемым ({app_id}); установка отменена"
        )
        return report

    # 1. Backup.
    try:
        record = create_backup(target_path, app_id, backup_root, original_bytes=original_bytes)
    except (OSError, BackupError) as exc:
        report["errors"].append(f"Не удалось создать резервную копию: {exc}. Оригинал не изменён.")
        return report
    report["backup"] = record.to_dict()

    # 2. Make sure the file was not changed while we were backing it up.
    try:
        with open(target_path, "rb") as fh:
            still = fh.read()
    except OSError as exc:
        report["errors"].append(f"Не удалось перечитать целевой файл перед записью: {exc}. Оригинал не изменён.")
        return report
    if sha256_bytes(still) != record.sha256:
        report["errors"].append(
            "Целевой файл изменился между резервным копированием и записью (возможно, Steam обновил схему). "
            "Установка отменена, оригинал не изменён."
        )
        return report

    # 3. Atomic write.
    try:
        atomic_write(target_path, built_bytes)
    except OSError as exc:
        report["errors"].append(
            f"Не удалось записать файл: {exc}. Оригинал не изменён; резервная копия сохранена (ID {record.backup_id})."
        )
        return report

    # 4. Read-back verification.
    verification = _verify_installed(target_path, built_bytes, str(app_id))
    report["verification"] = verification
    verified = bool(
        verification.get("bytes_equal")
        and verification.get("sha256_matches")
        and verification.get("parses")
        and verification.get("app_id_matches", True)
    )
    if not verified:
        report["errors"].append("Проверка установленного файла не пройдена: " + str(verification.get("error", "несовпадение данных")))
        # Automatic rollback.
        try:
            atomic_write(target_path, original_bytes)
            with open(target_path, "rb") as fh:
                rollback_ok = sha256_bytes(fh.read()) == record.sha256
        except OSError as exc:
            rollback_ok = False
            report["errors"].append(f"Автоматический откат не удался: {exc}")
        report["restored_from_backup"] = rollback_ok
        if rollback_ok:
            report["errors"].append("Оригинал автоматически восстановлен из резервной копии")
        _manifest_update(record, status="rolled_back" if rollback_ok else "broken")
        return report

    _manifest_update(
        record,
        installed_sha256=report["installed_sha256"],
        installed_at=_now_iso(),
        status="installed",
    )
    report["ok"] = True
    steam_running = is_steam_running()
    report["steam_running"] = steam_running
    if steam_running:
        report["warnings"].append(
            "Steam сейчас запущен. Уже работающий Steam не увидит изменения до перезапуска, а при следующем "
            "запуске в онлайн-режиме Steam обновляет схемы достижений и может перезаписать "
            "appcache\\stats\\UserGameStatsSchema_*.bin оригиналом. Порядок, при котором перевод виден в Steam: "
            "полностью закройте Steam → установите перевод → запустите Steam в автономном режиме → запустите игру. "
            "Подробнее: docs/steam-cache.md."
        )
    report["warnings"].append(
        "Steam может перезаписать appcache\\stats\\UserGameStatsSchema_*.bin при обновлении игры или проверке целостности. "
        "Если перевод пропал — запустите установку заново или восстановите оригинал из резервной копии."
    )
    return report


def restore_backup(
    backup: BackupRecord | str,
    *,
    target_path: Optional[str] = None,
    backup_root: Optional[str] = None,
    app_id: Optional[str] = None,
) -> dict[str, Any]:
    """Restore a schema file from a backup, with hash and parse verification."""
    report: dict[str, Any] = {
        "ok": False,
        "backup_id": backup if isinstance(backup, str) else backup.backup_id,
        "target_path": "",
        "sha256": "",
        "verification": None,
        "errors": [],
    }
    try:
        record = get_backup(backup, backup_root, app_id) if isinstance(backup, str) else backup
    except BackupError as exc:
        report["errors"].append(str(exc))
        return report
    if not os.path.isfile(record.backup_path):
        report["errors"].append(f"Файл резервной копии отсутствует: {record.backup_path}")
        return report
    try:
        with open(record.backup_path, "rb") as fh:
            backup_bytes = fh.read()
    except OSError as exc:
        report["errors"].append(f"Не удалось прочитать резервную копию: {exc}")
        return report
    if sha256_bytes(backup_bytes) != record.sha256:
        report["errors"].append(
            "Контрольная сумма резервной копии не совпадает с манифестом: копия повреждена, восстановление отменено"
        )
        return report
    try:
        parse_kv_binary(backup_bytes)
    except KVParseError as exc:
        report["errors"].append(f"Резервная копия не является корректной схемой: {exc}. Восстановление отменено")
        return report

    target = os.path.abspath(target_path or record.original_path)
    report["target_path"] = target
    parent = os.path.dirname(target)
    if not os.path.isdir(parent):
        report["errors"].append(
            f"Папка назначения не существует: {parent}. Укажите --to с путём к существующей папке."
        )
        return report
    try:
        atomic_write(target, backup_bytes)
    except OSError as exc:
        report["errors"].append(f"Не удалось восстановить файл: {exc}")
        return report
    verification = _verify_installed(target, backup_bytes, record.app_id)
    report["verification"] = verification
    report["sha256"] = verification.get("sha256", "")
    if not (
        verification.get("bytes_equal")
        and verification.get("sha256_matches")
        and verification.get("parses")
    ):
        report["errors"].append(
            "Проверка восстановленного файла не пройдена: " + str(verification.get("error", "несовпадение данных"))
        )
        return report
    _manifest_update(record, restored_at=_now_iso(), status="restored")
    report["ok"] = True
    return report
