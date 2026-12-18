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

from ..core.backup import atomic_write, default_backup_root, install_schema, sha256_bytes, sha256_file
from ..core.kv import KVParseError, KVType, parse_kv_binary
from ..core.languages import normalize_language
from ..core.processes import is_steam_running
from ..core.schema import SteamSchema, apply_translations
from . import control
from .autoinstall import infer_steam_root

__all__ = [
    "InstalledTranslation",
    "default_installed_root",
    "default_guard_log",
    "register_installed",
    "unregister_installed",
    "list_installed",
    "schema_manifest",
    "compare_schema_manifests",
    "guard_pass",
    "apply_stale_transfer",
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
    target_language: str = "russian"
    source_language: str = "english"
    original_path: str = ""
    original_sha256: str = ""
    baseline_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "target_path": self.target_path,
            "built_path": self.built_path,
            "sha256": self.sha256,
            "size": self.size,
            "registered_at": self.registered_at,
            "source": self.source,
            "target_language": self.target_language,
            "source_language": self.source_language,
            "original_path": self.original_path,
            "original_sha256": self.original_sha256,
            "baseline_sha256": self.baseline_sha256,
        }


# ======================================================================
# installed translations store
# ======================================================================
def _store_root(store_root: Optional[str]) -> str:
    return os.path.abspath(store_root or default_installed_root())


def _slot_sources(slot: Any, target_language: str) -> dict[str, Any]:
    target = normalize_language(target_language) or target_language.lower()
    result: dict[str, Any] = {}
    for lang in slot.languages():
        code = normalize_language(lang) or str(lang).lower()
        if code == target:
            continue
        text = slot.existing_text(lang)
        result[code] = text if text is not None else ""
    if slot.kind == "legacy_string":
        result["__legacy__"] = slot.existing_text("english") or ""
    return dict(sorted(result.items()))


def schema_manifest(raw_bytes: bytes, target_language: str = "russian") -> dict[str, Any]:
    """Build a structural/source manifest of a schema independent of target-language text."""
    kv = parse_kv_binary(raw_bytes)
    schema = SteamSchema(kv)
    stats_obj = kv.root.get_object("stats")
    stats_info: dict[str, Any] = {}
    if stats_obj is not None:
        for entry in stats_obj.entries:
            key = entry.key_text
            if entry.value.type != KVType.BEGIN or entry.value.obj is None:
                stats_info[key] = {"type": None, "bits": []}
                continue
            obj = entry.value.obj
            type_val = obj.get("type")
            bits = obj.get_object("bits")
            stats_info[key] = {
                "type": type_val.text if type_val is not None and type_val.type in (KVType.STRING, KVType.WIDESTRING) else None,
                "bits": [b.key_text for b in bits.entries] if bits is not None else [],
            }
    achievements: dict[str, Any] = {}
    for ach in sorted(schema.achievements, key=lambda a: a.key):
        achievements[ach.key] = {
            "api_name": ach.api_name,
            "location": f"stats/{ach.stat_id}/bits/{ach.bit_id}",
            "hidden": ach.hidden,
            "title": _slot_sources(ach.title, target_language),
            "description": _slot_sources(ach.desc, target_language),
        }
    groups: dict[str, Any] = {}
    for grp in sorted(schema.groups, key=lambda g: g.key):
        groups[grp.key] = {"group_id": grp.group_id, "title": _slot_sources(grp.title, target_language)}
    return {
        "app_id": schema.app_id,
        "gamename": schema.gamename,
        "version": schema.version,
        "stats": stats_info,
        "achievements": achievements,
        "groups": groups,
    }


def compare_schema_manifests(baseline: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Compare two manifests; ``compatible`` is True only for identical source content/structure."""
    base_ach = baseline.get("achievements") or {}
    new_ach = incoming.get("achievements") or {}
    base_groups = baseline.get("groups") or {}
    new_groups = incoming.get("groups") or {}
    new_keys = sorted(set(new_ach) - set(base_ach))
    removed_keys = sorted(set(base_ach) - set(new_ach))
    changed = []
    for key in sorted(set(base_ach) & set(new_ach)):
        old_item = base_ach[key]
        new_item = new_ach[key]
        fields = []
        for field in ("title", "description", "hidden", "location", "api_name"):
            if old_item.get(field) != new_item.get(field):
                fields.append(field)
        if fields:
            changed.append({"key": key, "fields": fields})
    new_group_keys = sorted(set(new_groups) - set(base_groups))
    removed_group_keys = sorted(set(base_groups) - set(new_groups))
    changed_groups = []
    for key in sorted(set(base_groups) & set(new_groups)):
        fields = [f for f in ("title", "group_id") if base_groups[key].get(f) != new_groups[key].get(f)]
        if fields:
            changed_groups.append({"key": key, "fields": fields})
    version_changed = baseline.get("version") != incoming.get("version")
    gamename_changed = baseline.get("gamename") != incoming.get("gamename")
    stats_changed = (baseline.get("stats") or {}) != (incoming.get("stats") or {})
    content_changed = any(
        (
            new_keys,
            removed_keys,
            changed,
            new_group_keys,
            removed_group_keys,
            changed_groups,
            version_changed,
            gamename_changed,
            stats_changed,
        )
    )
    return {
        "compatible": not content_changed,
        "content_changed": bool(content_changed),
        "version": {"old": baseline.get("version"), "new": incoming.get("version"), "changed": version_changed},
        "gamename": {"old": baseline.get("gamename"), "new": incoming.get("gamename"), "changed": gamename_changed},
        "stats_changed": stats_changed,
        "new_achievements": new_keys,
        "removed_achievements": removed_keys,
        "changed_achievements": changed,
        "new_groups": new_group_keys,
        "removed_groups": removed_group_keys,
        "changed_groups": changed_groups,
    }


def _extract_translations(raw_bytes: bytes, target_language: str) -> dict[str, dict[str, str]]:
    schema = SteamSchema(parse_kv_binary(raw_bytes))
    out: dict[str, dict[str, str]] = {}
    for ach in schema.achievements:
        title = ach.title.existing_text(target_language) or ""
        desc = ach.desc.existing_text(target_language) or ""
        if title or desc:
            out[ach.key] = {"title": title, "description": desc}
    for grp in schema.groups:
        title = grp.title.existing_text(target_language) or ""
        if title:
            out[grp.key] = {"title": title, "description": ""}
    return out


def _read_json(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: str, data: Any) -> None:
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def register_installed(
    app_id: str,
    built_bytes: bytes,
    target_path: str,
    *,
    store_root: Optional[str] = None,
    source: str = "",
    original_bytes: Optional[bytes] = None,
    target_language: Optional[str] = None,
    source_language: str = "english",
) -> dict[str, Any]:
    """Remember ``built_bytes`` as the desired translation and its baseline structure.

    ``original_bytes`` is the pristine schema before translation; it is stored
    as ``original.bin`` and used as the structural baseline by the guard.  If
    an existing baseline is present and no new original is supplied (for
    example re-registering an already installed translation), the existing
    baseline is preserved.
    """
    app_id = str(app_id or "").strip()
    if not app_id.isdigit():
        raise ValueError(f"Некорректный App ID для хранителя: {app_id!r}")
    if not built_bytes:
        raise ValueError("Пустые данные перевода")
    try:
        built_schema = SteamSchema(parse_kv_binary(built_bytes))
    except KVParseError as exc:
        raise ValueError(f"Собранный перевод не является корректной схемой: {exc}") from exc
    if str(app_id) != str(built_schema.app_id) and built_schema.app_id:
        raise ValueError(f"App ID перевода ({built_schema.app_id}) не совпадает с {app_id}")
    root = _store_root(store_root)
    directory = os.path.join(root, app_id)
    os.makedirs(directory, exist_ok=True)
    old_meta = _read_json(os.path.join(directory, "meta.json")) or {}
    if not isinstance(old_meta, dict):
        old_meta = {}
    lang = normalize_language(target_language or old_meta.get("target_language") or "russian") or "russian"
    src_lang = normalize_language(source_language or old_meta.get("source_language") or "english") or "english"
    built_sha = sha256_bytes(built_bytes)
    original_path = os.path.join(directory, "original.bin")
    existing_original = b""
    if os.path.isfile(original_path):
        try:
            existing_original = open(original_path, "rb").read()
            parse_kv_binary(existing_original)
        except (OSError, KVParseError):
            existing_original = b""
    baseline_bytes: Optional[bytes] = None
    if original_bytes is not None and original_bytes != built_bytes:
        try:
            parse_kv_binary(original_bytes)
        except KVParseError as exc:
            raise ValueError(f"Базовая схема не является корректной: {exc}") from exc
        baseline_bytes = original_bytes
        atomic_write(original_path, original_bytes)
    elif existing_original:
        baseline_bytes = existing_original
    else:
        baseline_bytes = built_bytes
        if os.path.exists(original_path):
            try:
                os.unlink(original_path)
            except OSError:
                pass
    built_path = os.path.join(directory, f"UserGameStatsSchema_{app_id}.bin")
    atomic_write(built_path, built_bytes)
    try:
        baseline_manifest = schema_manifest(baseline_bytes, lang)
    except KVParseError as exc:
        raise ValueError(f"Не удалось построить структуру базовой схемы: {exc}") from exc
    try:
        translations = _extract_translations(built_bytes, lang)
    except KVParseError:
        translations = {}
    # persistence
    atomic_write(
        os.path.join(directory, "structure.json"),
        (json.dumps(baseline_manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    atomic_write(
        os.path.join(directory, "translations.json"),
        (json.dumps(translations, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    for stale_name in ("stale-report.json", "proposed.bin", "proposed.json"):
        try:
            os.unlink(os.path.join(directory, stale_name))
        except OSError:
            pass
    meta = {
        "app_id": app_id,
        "target_path": os.path.abspath(target_path),
        "schema_filename": os.path.basename(target_path),
        "sha256": built_sha,
        "size": len(built_bytes),
        "registered_at": _now_iso(),
        "source": source or "",
        "target_language": lang,
        "source_language": src_lang,
        "original_sha256": sha256_bytes(baseline_bytes) if original_bytes is not None and original_bytes != built_bytes else (
            sha256_bytes(existing_original) if existing_original else ""
        ),
        "baseline_sha256": sha256_bytes(baseline_bytes),
    }
    meta_path = os.path.join(directory, "meta.json")
    _write_json(meta_path, meta)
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
                target_language=str(meta.get("target_language") or "russian"),
                source_language=str(meta.get("source_language") or "english"),
                original_path=os.path.join(directory, "original.bin"),
                original_sha256=str(meta.get("original_sha256") or ""),
                baseline_sha256=str(meta.get("baseline_sha256") or ""),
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


def _load_entry_structure(entry: InstalledTranslation) -> Optional[dict[str, Any]]:
    data = _read_json(os.path.join(entry.store_dir, "structure.json"))
    if isinstance(data, dict) and isinstance(data.get("achievements"), dict):
        return data
    built = _load_built(entry)
    if built is not None:
        try:
            return schema_manifest(built, entry.target_language)
        except KVParseError:
            return None
    return None


def build_transfer_proposal(
    entry: InstalledTranslation,
    incoming_bytes: bytes,
    incoming_manifest: dict[str, Any],
    baseline_manifest: dict[str, Any],
    comparison: dict[str, Any],
) -> dict[str, Any]:
    """Safely transfer translations from the old schema to a new schema by stable IDs.

    A field is transferred only when its source-language texts (all non-target
    languages) are identical in the baseline and the new schema.  New
    achievements stay untranslated; removed achievements are dropped; fields
    whose source text changed are skipped and reported.
    """
    built = _load_built(entry)
    translations = _read_json(os.path.join(entry.store_dir, "translations.json"))
    if not isinstance(translations, dict) and built is not None:
        try:
            translations = _extract_translations(built, entry.target_language)
        except KVParseError:
            translations = {}
    base_ach = baseline_manifest.get("achievements") or {}
    new_ach = incoming_manifest.get("achievements") or {}
    base_groups = baseline_manifest.get("groups") or {}
    new_groups = incoming_manifest.get("groups") or {}
    entries: dict[str, dict[str, str]] = {}
    skipped_changed: list[dict[str, Any]] = []
    skipped_no_baseline: list[str] = []
    for key, values in translations.items():
        if not isinstance(values, dict):
            continue
        is_group = key in base_groups or key in new_groups
        base_item = base_groups.get(key) if is_group else base_ach.get(key)
        new_item = new_groups.get(key) if is_group else new_ach.get(key)
        if new_item is None:
            continue  # removed achievement/group
        if base_item is None:
            skipped_no_baseline.append(key)
            continue
        fields = ("title",) if is_group else ("title", "description")
        out: dict[str, str] = {}
        for field in fields:
            text = values.get(field) or ""
            if not str(text).strip():
                continue
            if field not in base_item or field not in new_item:
                skipped_changed.append({"key": key, "field": field, "reason": "missing_field"})
                continue
            if base_item.get(field) != new_item.get(field):
                skipped_changed.append({"key": key, "field": field, "reason": "source_changed"})
                continue
            out[field] = str(text)
        if out:
            entries[key] = out
    try:
        result = apply_translations(
            incoming_bytes,
            entries,
            target_language=entry.target_language,
            source_language=entry.source_language,
        )
    except Exception as exc:  # noqa: BLE001 - never break the guard on a proposal error
        return {"ok": False, "path": "", "sha256": "", "entries": len(entries), "skipped_changed_sources": skipped_changed,
                "skipped_no_baseline": skipped_no_baseline, "errors": [str(exc)], "warnings": []}
    report = result.to_dict()
    proposal: dict[str, Any] = {
        "ok": bool(result.ok and result.data is not None),
        "path": "",
        "sha256": sha256_bytes(result.data) if result.data is not None else "",
        "entries": len(entries),
        "changed": report.get("changed", 0),
        "skipped_changed_sources": skipped_changed,
        "skipped_no_baseline": skipped_no_baseline,
        "new_achievements": list(comparison.get("new_achievements") or []),
        "removed_achievements": list(comparison.get("removed_achievements") or []),
        "changed_achievements": list(comparison.get("changed_achievements") or []),
        "errors": list(report.get("errors") or []),
        "warnings": list(report.get("warnings") or []),
    }
    if proposal["ok"] and result.data is not None:
        proposed_path = os.path.join(entry.store_dir, "proposed.bin")
        atomic_write(proposed_path, result.data)
        proposal["path"] = proposed_path
    return proposal


def _stale_report_path(entry: InstalledTranslation) -> str:
    return os.path.join(entry.store_dir, "stale-report.json")


def _remove_stale_artifacts(entry: InstalledTranslation) -> None:
    for name in ("stale-report.json", "proposed.bin", "proposed.json"):
        try:
            os.unlink(os.path.join(entry.store_dir, name))
        except OSError:
            pass


def apply_stale_transfer(
    app_id: str,
    *,
    store_root: Optional[str] = None,
    backup_root: Optional[str] = None,
    steam_root: Optional[str] = None,
) -> dict[str, Any]:
    """Install a previously prepared transfer proposal for a stale schema."""
    entries = {e.app_id: e for e in list_installed(store_root)}
    entry = entries.get(str(app_id))
    result: dict[str, Any] = {"ok": False, "app_id": str(app_id), "errors": [], "install": None, "registered": None}
    if entry is None:
        result["errors"].append(f"Перевод для App ID {app_id} не зарегистрирован в хранителе")
        return result
    stale = _read_json(_stale_report_path(entry))
    if not isinstance(stale, dict):
        result["errors"].append("Нет отчёта о несовместимой схеме (stale-report.json)")
        return result
    proposal = stale.get("proposal") or {}
    proposed_path = str(proposal.get("path") or "")
    if not proposal.get("ok") or not proposed_path or not os.path.isfile(proposed_path):
        result["errors"].append("Безопасный перенос перевода не был сформирован; см. stale-report.json")
        return result
    try:
        proposed_bytes = open(proposed_path, "rb").read()
    except OSError as exc:
        result["errors"].append(f"Не удалось прочитать proposed.bin: {exc}")
        return result
    if proposal.get("sha256") and sha256_bytes(proposed_bytes) != proposal["sha256"]:
        result["errors"].append("proposed.bin повреждён (SHA-256 не совпадает с отчётом)")
        return result
    steam_roots = _steam_roots_for_guard([entry], steam_root)
    target = _resolve_target(entry, steam_roots)
    if not target or not os.path.isfile(target):
        result["errors"].append("Целевой файл схемы не найден")
        return result
    try:
        current_bytes = open(target, "rb").read()
        current_sha = sha256_bytes(current_bytes)
    except OSError as exc:
        result["errors"].append(f"Не удалось прочитать текущую схему: {exc}")
        return result
    expected_incoming = str(stale.get("incoming_sha256") or "")
    if expected_incoming and current_sha != expected_incoming:
        result["errors"].append(
            "Файл схемы изменился после формирования отчёта (SHA-256 не совпадает); "
            "запустите guard --once для нового анализа"
        )
        return result
    install = install_schema(proposed_bytes, target, entry.app_id, backup_root)
    result["install"] = install
    if not install.get("ok"):
        result["errors"].extend(install.get("errors") or ["установка перенесённого перевода не выполнена"])
        return result
    try:
        reg = register_installed(
            entry.app_id,
            proposed_bytes,
            target,
            store_root=store_root,
            source="stale-transfer",
            original_bytes=current_bytes,
            target_language=entry.target_language,
            source_language=entry.source_language,
        )
    except (OSError, ValueError) as exc:
        result["errors"].append(f"Перевод установлен, но не зарегистрирован: {exc}")
        return result
    result["registered"] = reg
    result["ok"] = True
    result["target_path"] = target
    return result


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
    account: Optional[str] = None,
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
            preference = control.set_steam_offline_preference(root, True, backup_root=backup_root, account=account)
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

    # 2. Restore every registered translation that was overwritten with a
    #    structurally compatible schema.  If Steam delivered a really new
    #    schema (new/changed source data), never overwrite it: pause restoration
    #    and prepare a safe transfer proposal by stable IDs.
    restored = 0
    stale = 0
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
            _remove_stale_artifacts(entry)
            continue
        stale_previous = _read_json(_stale_report_path(entry))
        if (
            isinstance(stale_previous, dict)
            and str(stale_previous.get("incoming_sha256") or "") == current
        ):
            continue  # already reported and paused for this exact incoming schema
        built = _load_built(entry)
        if built is None:
            errors.append(
                f"App ID {entry.app_id}: сохранённый перевод повреждён или отсутствует ({entry.built_path})"
            )
            continue
        try:
            parse_kv_binary(built)
        except KVParseError as exc:
            errors.append(f"App ID {entry.app_id}: сохранённый перевод не разбирается ({exc}); восстановление отменено")
            continue
        try:
            with open(target, "rb") as fh:
                incoming_bytes = fh.read()
            incoming_manifest = schema_manifest(incoming_bytes, entry.target_language)
        except (OSError, KVParseError) as exc:
            events.append(
                {
                    "type": "unreadable_schema",
                    "app_id": entry.app_id,
                    "target": target,
                    "sha256": current,
                    "error": str(exc),
                }
            )
            continue
        baseline_manifest = _load_entry_structure(entry)
        if baseline_manifest is None:
            try:
                baseline_manifest = schema_manifest(built, entry.target_language)
            except KVParseError as exc:
                errors.append(f"App ID {entry.app_id}: не удалось построить структуру базовой схемы: {exc}")
                continue
        comparison = compare_schema_manifests(baseline_manifest, incoming_manifest)
        if comparison["compatible"]:
            try:
                if sha256_file(target) != current:
                    continue  # file changed while we were checking; re-evaluate next cycle
                atomic_write(target, built)
                after = sha256_file(target)
                if after != entry.sha256:
                    raise OSError("контрольная сумма после записи не совпала")
                restored += 1
                _remove_stale_artifacts(entry)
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
            continue
        # Structurally different schema: keep the new file untouched and pause.
        proposal = build_transfer_proposal(
            entry, incoming_bytes, incoming_manifest, baseline_manifest, comparison
        )
        incoming_path = os.path.join(entry.store_dir, f"incoming-{current[:12]}.bin")
        try:
            atomic_write(incoming_path, incoming_bytes)
        except OSError:
            incoming_path = ""
        report = {
            "app_id": entry.app_id,
            "detected_at": _now_iso(),
            "status": "stale_schema",
            "target_path": target,
            "incoming_sha256": current,
            "baseline_sha256": entry.baseline_sha256 or "",
            "built_sha256": entry.sha256,
            "target_language": entry.target_language,
            "incoming_copy": incoming_path,
            "changes": comparison,
            "proposal": proposal,
            "message": (
                "Схема достижений изменилась (обновление игры или новая версия схемы). "
                "Автоматическое восстановление старого перевода остановлено; новая схема сохранена. "
                "Проверьте stale-report.json и при необходимости примените proposed.bin командой "
                f"achloc guard --apply-transfer {entry.app_id}."
            ),
        }
        try:
            _write_json(_stale_report_path(entry), report)
        except OSError as exc:
            errors.append(f"App ID {entry.app_id}: не удалось сохранить stale-report.json: {exc}")
        stale += 1
        events.append(
            {
                "type": "stale_schema",
                "app_id": entry.app_id,
                "target": target,
                "incoming_sha256": current,
                "report_path": _stale_report_path(entry),
                "proposed_path": proposal.get("path", ""),
                "new_achievements": len(comparison.get("new_achievements") or []),
                "removed_achievements": len(comparison.get("removed_achievements") or []),
                "changed_achievements": len(comparison.get("changed_achievements") or []),
                "version_changed": bool(comparison.get("version", {}).get("changed")),
                "stats_changed": bool(comparison.get("stats_changed")),
            }
        )

    result: dict[str, Any] = {
        "ok": not errors,
        "timestamp": _now_iso(),
        "checked": len(entries),
        "restored": restored,
        "stale": stale,
        "offline_enforced": offline_enforced,
        "steam_running": running,
        "force_offline": bool(force_offline),
        "account": account or "",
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
    account: Optional[str] = None,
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
    stale_total = 0
    offline_total = 0
    errors_total = 0
    last: dict[str, Any] = {}
    try:
        while True:
            last = guard_pass(
                store_root=store_root,
                backup_root=backup_root,
                force_offline=force_offline,
                account=account,
                steam_root=steam_root,
            )
            cycles += 1
            restored_total += int(last.get("restored", 0))
            stale_total += int(last.get("stale", 0))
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
            "stale_total": stale_total,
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
    account: Optional[str] = None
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
        elif arg == "--account" and index + 1 < len(args):
            index += 1
            account = args[index]
        elif arg == "--steam" and index + 1 < len(args):
            index += 1
            steam_root = args[index]
        index += 1
    result = run_guard(once=once, interval=interval, force_offline=force_offline, account=account, steam_root=steam_root)
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
