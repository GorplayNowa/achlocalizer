"""Localization project: the working state between schema and built binary.

A project stores, for every achievement (and achievement group), the original
source text, the existing translation found in the schema and the desired
translation.  It can be saved as JSON, exported to CSV/JSON/YAML for
translators and merged back from any of those formats.

Matching on import is done by stable identifiers, never by row order or by
the translated text: the achievement API name (``key``), the binary path
(``internal_id`` such as ``stats/0/bits/1``) or a unique API name.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field as dc_field
from typing import Any, Iterable, Optional

from ..core.kv import KVParseError, parse_kv_binary
from ..core.languages import normalize_language
from ..core.schema import (
    Achievement,
    BuildResult,
    SteamSchema,
    TextSlot,
    apply_translations,
)
from ..formats.model import FieldEdit, ImportReport, TranslationPayload

__all__ = [
    "FORMAT_NAME",
    "FORMAT_VERSION",
    "FieldState",
    "ProjectItem",
    "LocalizationProject",
    "item_internal_id",
]

FORMAT_NAME = "achlocievement-localization"
FORMAT_VERSION = 1

FIELD_ALIASES = {
    "title": "title",
    "name": "title",
    "display_name": "title",
    "название": "title",
    "description": "description",
    "desc": "description",
    "display_desc": "description",
    "описание": "description",
}


def normalize_field_name(value: str) -> Optional[str]:
    return FIELD_ALIASES.get((value or "").strip().lower())


def item_internal_id(kind: str, stat_id: str = "", bit_id: str = "", group_id: str = "") -> str:
    if kind == "group":
        return f"groups/{group_id}"
    return f"stats/{stat_id}/bits/{bit_id}"


@dataclass
class FieldState:
    """State of one localizable text field."""

    original: str = ""
    translation: str = ""
    existing: str = ""  # translation that was already present in the schema
    legacy: bool = False  # stored as a plain STRING, not a language map

    @property
    def translatable(self) -> bool:
        return not self.legacy

    @property
    def status(self) -> str:
        if self.legacy:
            return "unsupported"
        if not self.translation.strip():
            return "untranslated"
        if self.original and self.translation == self.original:
            return "same_as_source"
        return "translated"

    @property
    def done(self) -> bool:
        return self.status in ("translated", "same_as_source")

    @property
    def changed(self) -> bool:
        """True when the desired translation differs from the schema's text."""
        return (not self.legacy) and self.translation != self.existing

    def to_dict(self) -> dict[str, Any]:
        return {
            "original": self.original,
            "translation": self.translation,
            "status": self.status,
            "changed": self.changed,
            "existing_in_schema": self.existing,
            "legacy": self.legacy,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "FieldState":
        if data is None:
            return cls()
        if isinstance(data, str):
            return cls(translation=data)
        if not isinstance(data, dict):
            raise ValueError(f"Некорректное описание поля перевода: {type(data).__name__}")
        original = data.get("original")
        if original is None:
            original = data.get("source", "")
        translation = data.get("translation")
        if translation is None:
            translation = data.get("target", data.get("text", ""))
        existing = data.get("existing_in_schema")
        if existing is None:
            existing = data.get("existing", data.get("schema_existing", data.get("schema_translation", "")))
        return cls(
            original=str(original or ""),
            translation=str(translation or ""),
            existing=str(existing or ""),
            legacy=bool(data.get("legacy", False)),
        )


@dataclass
class ProjectItem:
    key: str
    kind: str = "achievement"  # "achievement" | "group"
    api_name: str = ""
    internal_id: str = ""
    stat_id: str = ""
    bit_id: str = ""
    hidden: Optional[int] = None
    icon: Optional[str] = None
    icon_gray: Optional[str] = None
    title: FieldState = dc_field(default_factory=FieldState)
    desc: Optional[FieldState] = None

    # -- field access ---------------------------------------------------
    def fields(self) -> list[tuple[str, FieldState]]:
        result = [("title", self.title)]
        if self.desc is not None:
            result.append(("description", self.desc))
        return result

    def get_field(self, name: str) -> Optional[FieldState]:
        norm = normalize_field_name(name)
        if norm == "title":
            return self.title
        if norm == "description":
            return self.desc
        return None

    # -- computed state -------------------------------------------------
    @property
    def legacy(self) -> bool:
        return any(state.legacy for _n, state in self.fields())

    @property
    def status(self) -> str:
        states = [state for _n, state in self.fields() if state.translatable]
        if not states:
            return "unsupported"
        done = sum(1 for state in states if state.done)
        if done == len(states):
            return "complete"
        if done > 0:
            return "partial"
        return "untranslated"

    @property
    def changed(self) -> bool:
        return any(state.changed for _n, state in self.fields())

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "key": self.key,
            "kind": self.kind,
            "api_name": self.api_name,
            "internal_id": self.internal_id,
            "status": self.status,
            "changed": self.changed,
            "title": self.title.to_dict(),
        }
        if self.kind == "achievement":
            data["stat_id"] = self.stat_id
            data["bit_id"] = self.bit_id
            if self.hidden is not None:
                data["hidden"] = self.hidden
            if self.icon is not None:
                data["icon"] = self.icon
            if self.icon_gray is not None:
                data["icon_gray"] = self.icon_gray
        if self.desc is not None:
            data["description"] = self.desc.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProjectItem":
        if not isinstance(data, dict):
            raise ValueError("Элемент проекта должен быть объектом")
        title_data = data.get("title")
        if title_data is None:
            title_data = data.get("name")
        title = FieldState.from_dict(title_data)
        desc_data = data.get("description")
        if desc_data is None:
            desc_data = data.get("desc")
        desc = FieldState.from_dict(desc_data) if desc_data is not None else None
        kind = str(data.get("kind") or ("group" if desc is None and str(data.get("internal_id", "")).startswith("groups/") else "achievement"))
        if kind != "group" and desc is None:
            desc = FieldState()
        internal_id = str(data.get("internal_id") or "")
        stat_id = str(data.get("stat_id") or "")
        bit_id = str(data.get("bit_id") or "")
        if internal_id and not stat_id and not bit_id and kind == "achievement":
            parts = internal_id.split("/")
            if len(parts) == 4 and parts[0] == "stats" and parts[2] == "bits":
                stat_id, bit_id = parts[1], parts[3]
        api_name = str(data.get("api_name") or "")
        key = str(data.get("key") or api_name or internal_id)
        if not key:
            raise ValueError("Элемент проекта без key/api_name/internal_id")
        if not internal_id:
            if kind == "group":
                gid = key.split("/")[-1] if "/" in key else key
                internal_id = f"groups/{gid}"
            elif stat_id or bit_id:
                internal_id = item_internal_id(kind, stat_id, bit_id)
        hidden = data.get("hidden")
        return cls(
            key=key,
            kind=kind,
            api_name=api_name,
            internal_id=internal_id,
            stat_id=stat_id,
            bit_id=bit_id,
            hidden=int(hidden) if hidden is not None else None,
            icon=data.get("icon"),
            icon_gray=data.get("icon_gray"),
            title=title,
            desc=desc,
        )


def _field_from_slot(slot: TextSlot, source_language: str, target_language: str) -> FieldState:
    if slot.kind == "legacy_string":
        return FieldState(
            original=slot.existing_text(source_language) or "",
            translation="",
            existing="",
            legacy=True,
        )
    original = slot.source_text(source_language)
    existing = slot.existing_text(target_language) or ""
    return FieldState(original=original, translation=existing, existing=existing, legacy=False)


class LocalizationProject:
    """Editable localization state for one schema."""

    def __init__(
        self,
        *,
        app_id: str,
        gamename: str = "",
        source_language: str = "english",
        target_language: str = "russian",
        items: Optional[Iterable[ProjectItem]] = None,
        schema_path: str = "",
        schema_filename: str = "",
        schema_sha256: str = "",
        schema_size: int = 0,
        version: Any = None,
    ):
        self.app_id = str(app_id)
        self.gamename = gamename
        self.source_language = normalize_language(source_language) or "english"
        self.target_language = normalize_language(target_language) or "russian"
        self.items: list[ProjectItem] = list(items) if items else []
        self.schema_path = schema_path  # last known original schema location (hint)
        self.schema_filename = schema_filename or (os.path.basename(schema_path) if schema_path else "")
        self.schema_sha256 = schema_sha256
        self.schema_size = schema_size
        self.version = version
        self._by_key: dict[str, ProjectItem] = {}
        self._by_internal: dict[str, ProjectItem] = {}
        self._by_api: dict[str, list[ProjectItem]] = {}
        self.reindex()

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------
    @classmethod
    def from_schema(
        cls,
        schema: SteamSchema,
        *,
        source_language: str = "english",
        target_language: str = "russian",
        raw_bytes: Optional[bytes] = None,
    ) -> "LocalizationProject":
        source_language = normalize_language(source_language) or "english"
        target_language = normalize_language(target_language) or "russian"
        items: list[ProjectItem] = []
        for ach in schema.achievements:
            items.append(
                ProjectItem(
                    key=ach.key,
                    kind="achievement",
                    api_name=ach.api_name,
                    internal_id=item_internal_id("achievement", ach.stat_id, ach.bit_id),
                    stat_id=ach.stat_id,
                    bit_id=ach.bit_id,
                    hidden=ach.hidden,
                    icon=ach.icon,
                    icon_gray=ach.icon_gray,
                    title=_field_from_slot(ach.title, source_language, target_language),
                    desc=_field_from_slot(ach.desc, source_language, target_language),
                )
            )
        for group in schema.groups:
            items.append(
                ProjectItem(
                    key=group.key,
                    kind="group",
                    api_name="",
                    internal_id=item_internal_id("group", group_id=group.group_id),
                    title=_field_from_slot(group.title, source_language, target_language),
                    desc=None,
                )
            )
        if raw_bytes is None and schema.path and os.path.isfile(schema.path):
            try:
                with open(schema.path, "rb") as fh:
                    raw_bytes = fh.read()
            except OSError:
                raw_bytes = None
        return cls(
            app_id=schema.app_id,
            gamename=schema.gamename,
            source_language=source_language,
            target_language=target_language,
            items=items,
            schema_path=schema.path or "",
            schema_sha256=hashlib.sha256(raw_bytes).hexdigest() if raw_bytes is not None else "",
            schema_size=len(raw_bytes) if raw_bytes is not None else 0,
            version=schema.version,
        )

    @classmethod
    def from_schema_bytes(
        cls,
        raw_bytes: bytes,
        *,
        source_language: str = "english",
        target_language: str = "russian",
        path: Optional[str] = None,
        app_id: Optional[str] = None,
    ) -> "LocalizationProject":
        kv = parse_kv_binary(raw_bytes)
        schema = SteamSchema(kv, path=path, app_id=app_id)
        project = cls.from_schema(
            schema,
            source_language=source_language,
            target_language=target_language,
            raw_bytes=raw_bytes,
        )
        project.schema_path = path or ""
        return project

    # ------------------------------------------------------------------
    # indexing & lookup
    # ------------------------------------------------------------------
    def reindex(self) -> None:
        self._by_key = {}
        self._by_internal = {}
        self._by_api = {}
        for item in self.items:
            self._by_key[item.key] = item
            if item.internal_id:
                self._by_internal[item.internal_id] = item
            if item.api_name:
                self._by_api.setdefault(item.api_name, []).append(item)

    @property
    def achievements(self) -> list[ProjectItem]:
        return [item for item in self.items if item.kind == "achievement"]

    @property
    def groups(self) -> list[ProjectItem]:
        return [item for item in self.items if item.kind == "group"]

    def item_by_key(self, key: str) -> Optional[ProjectItem]:
        return self._by_key.get(key)

    def resolve(self, *, key: str = "", internal_id: str = "", api_name: str = "") -> tuple[Optional[ProjectItem], str]:
        """Resolve a project item from stable identifiers.

        ``key`` (stable achievement key / API name) is authoritative; the
        binary path ``internal_id`` and a unique ``api_name`` are alternatives.
        If two identifiers point to *different* items the row is rejected as
        ``conflicting_ids`` instead of silently modifying the wrong text.

        Returns ``(item, reason)``; ``reason`` explains failures.
        """
        key = (key or "").strip()
        internal_id = (internal_id or "").strip()
        api_name = (api_name or "").strip()
        found: list[ProjectItem] = []
        ambiguous = False

        def add(item: Optional[ProjectItem]) -> None:
            if item is not None and item not in found:
                found.append(item)

        if key and key in self._by_key:
            add(self._by_key[key])
        if internal_id and internal_id in self._by_internal:
            add(self._by_internal[internal_id])
        for candidate in (api_name, key):
            if not candidate:
                continue
            matches = self._by_api.get(candidate, [])
            if len(matches) == 1:
                add(matches[0])
            elif len(matches) > 1:
                ambiguous = True
        if not found:
            # A SAL-style description key: "<api name>_opis"
            for candidate in (api_name, key):
                if candidate.endswith("_opis"):
                    matches = self._by_api.get(candidate[: -len("_opis")], [])
                    if len(matches) == 1:
                        add(matches[0])
        if len(found) == 1:
            # An explicit stable key or binary path disambiguates duplicate API names.
            if ambiguous and not ((key and key in self._by_key) or (internal_id and internal_id in self._by_internal)):
                return None, "ambiguous_api_name"
            return found[0], ""
        if len(found) > 1:
            return None, "conflicting_ids"
        if ambiguous:
            return None, "ambiguous_api_name"
        return None, "unknown_id"

    # ------------------------------------------------------------------
    # serialization
    # ------------------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        total_fields = 0
        translated_fields = 0
        same_fields = 0
        untranslated_fields = 0
        unsupported_fields = 0
        for item in self.items:
            for _name, state in item.fields():
                total_fields += 1
                status = state.status
                if status == "translated":
                    translated_fields += 1
                elif status == "same_as_source":
                    same_fields += 1
                elif status == "untranslated":
                    untranslated_fields += 1
                else:
                    unsupported_fields += 1
        achievements = [it for it in self.items if it.kind == "achievement"]
        statuses = [it.status for it in achievements]
        return {
            "items": len(self.items),
            "achievements": len(achievements),
            "groups": sum(1 for it in self.items if it.kind == "group"),
            "fields_total": total_fields,
            "fields_translated": translated_fields,
            "fields_same_as_source": same_fields,
            "fields_untranslated": untranslated_fields,
            "fields_unsupported": unsupported_fields,
            "achievements_complete": sum(1 for s in statuses if s == "complete"),
            "achievements_partial": sum(1 for s in statuses if s == "partial"),
            "achievements_untranslated": sum(1 for s in statuses if s == "untranslated"),
            "achievements_changed": sum(1 for it in achievements if it.changed),
            "items_changed": sum(1 for it in self.items if it.changed),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": FORMAT_NAME,
            "format_version": FORMAT_VERSION,
            "app_id": self.app_id,
            "gamename": self.gamename,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "schema_file": self.schema_filename,
            "schema_path": self.schema_path,
            "schema_sha256": self.schema_sha256,
            "stats": self.stats(),
            "items": [item.to_dict() for item in self.items],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, strict_format: bool = False) -> "LocalizationProject":
        if not isinstance(data, dict):
            raise ValueError("Файл проекта должен быть JSON-объектом")
        fmt = data.get("format")
        if strict_format and fmt != FORMAT_NAME:
            raise ValueError(
                f"Неизвестный формат файла проекта: {fmt!r} (ожидается {FORMAT_NAME!r})"
            )
        items_data = data.get("items")
        if items_data is None:
            # Simple mapping {"ACH_NAME": {"title": ..., "description": ...}}
            items_data = cls._items_from_mapping(data)
        if not isinstance(items_data, list):
            raise ValueError("Поле 'items' должно быть списком")
        items = [ProjectItem.from_dict(entry) for entry in items_data]
        project = cls(
            app_id=str(data.get("app_id") or ""),
            gamename=str(data.get("gamename") or ""),
            source_language=str(data.get("source_language") or "english"),
            target_language=str(data.get("target_language") or "russian"),
            items=items,
            schema_path=str(data.get("schema_path") or ""),
            schema_filename=str(data.get("schema_file") or data.get("schema_filename") or ""),
            schema_sha256=str(data.get("schema_sha256") or ""),
            version=data.get("version"),
        )
        return project

    @staticmethod
    def _items_from_mapping(data: dict[str, Any]) -> list[dict[str, Any]]:
        """Build items from a simple ``{api_name: text}`` or ``{api_name: {title, description}}`` mapping."""
        items: list[dict[str, Any]] = []
        for key, value in data.items():
            if not isinstance(key, str) or key.startswith("_") or key in (
                "format",
                "format_version",
                "app_id",
                "gamename",
                "source_language",
                "target_language",
                "items",
            ):
                continue
            if isinstance(value, str):
                items.append({"key": key, "api_name": key, "title": {"translation": value}, "description": {"translation": ""}})
            elif isinstance(value, dict):
                entry: dict[str, Any] = {"key": key, "api_name": key}
                for field_name in ("title", "name", "description", "desc"):
                    if field_name in value:
                        entry["title" if field_name in ("title", "name") else "description"] = value[field_name]
                items.append(entry)
        return items

    def save(self, path: str) -> None:
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "LocalizationProject":
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        project = cls.from_dict(data)
        return project

    # ------------------------------------------------------------------
    # import / merge
    # ------------------------------------------------------------------
    def merge_payload(
        self,
        payload: TranslationPayload,
        *,
        source: str = "",
        allow_language_mismatch: bool = False,
    ) -> ImportReport:
        """Merge a parsed translation file into this project.

        Rules:
        * rows are matched by stable identifiers (key / internal_id / unique API name);
        * empty or missing translations never overwrite existing text;
        * duplicate rows for the same field: identical values are counted once,
          conflicting values keep the first non-empty value and are reported;
        * unknown identifiers and original-text mismatches are reported, not fatal
          (except App ID / target-language mismatch, which rejects the file).
        """
        report = ImportReport(
            format=payload.format,
            source=source,
            encoding=payload.encoding,
            rows_total=payload.rows_total,
            edits_total=len(payload.edits),
        )
        for message in payload.warnings:
            report.add_warning(message)

        if payload.app_id and self.app_id and str(payload.app_id).strip() != str(self.app_id).strip():
            report.add_error(
                f"Файл относится к другой игре: App ID {payload.app_id}, в проекте App ID {self.app_id}"
            )
            return report
        if payload.target_language:
            incoming = normalize_language(str(payload.target_language))
            if incoming and incoming.lower() != self.target_language.lower():
                if allow_language_mismatch:
                    report.add_warning(
                        f"Язык перевода в файле ({incoming}) не совпадает с языком проекта "
                        f"({self.target_language}); импорт продолжен принудительно"
                    )
                else:
                    report.add_error(
                        f"Файл предназначен для языка '{incoming}', а проект нацелен на "
                        f"'{self.target_language}'. Используйте --force-language, чтобы импортировать всё равно"
                    )
                    return report
        if payload.source_language and normalize_language(str(payload.source_language)).lower() != self.source_language.lower():
            report.add_warning(
                f"Исходный язык файла ({payload.source_language}) отличается от языка проекта "
                f"({self.source_language}); сопоставление выполняется по ID, а не по тексту"
            )

        seen: dict[tuple[str, str], str] = {}
        reported_legacy: set[str] = set()
        for edit in payload.edits:
            item, reason = self.resolve(
                key=edit.key, internal_id=edit.internal_id, api_name=edit.api_name
            )
            if item is None:
                report.unknown.append(
                    {
                        "row": edit.row,
                        "key": edit.key,
                        "api_name": edit.api_name,
                        "internal_id": edit.internal_id,
                        "field": edit.field,
                        "reason": reason,
                    }
                )
                continue
            field_norm = normalize_field_name(edit.field)
            if edit.translation is None:
                report.skipped_missing += 1
                continue
            translation = edit.translation
            if translation.strip() == "":
                # An empty cell never erases or overwrites an existing translation,
                # and empty cells in non-applicable columns (e.g. the description
                # of a group row in a wide CSV) are simply ignored.
                report.skipped_empty += 1
                continue
            state = item.get_field(field_norm or "")
            if state is None:
                report.unknown.append(
                    {
                        "row": edit.row,
                        "key": edit.key,
                        "api_name": item.api_name,
                        "internal_id": item.internal_id,
                        "field": edit.field,
                        "reason": "field_not_found",
                    }
                )
                report.skipped_unsupported += 1
                continue
            if not state.translatable:
                report.skipped_unsupported += 1
                if item.key not in reported_legacy:
                    reported_legacy.add(item.key)
                    report.add_warning(
                        f"{item.key}: поле хранится как обычная строка (legacy) и не может быть "
                        "переведено обычным импортом; используйте --convert-legacy при сборке"
                    )
                continue
            if edit.original not in (None, "") and state.original and edit.original != state.original:
                report.original_mismatches.append(
                    {
                        "row": edit.row,
                        "key": item.key,
                        "field": field_norm or edit.field,
                        "expected": state.original,
                        "got": edit.original,
                    }
                )

            slot = (item.key, field_norm or edit.field)
            if slot in seen:
                if seen[slot] == translation:
                    report.duplicates += 1
                else:
                    report.conflicts.append(
                        {
                            "row": edit.row,
                            "key": item.key,
                            "field": slot[1],
                            "kept": seen[slot],
                            "ignored": translation,
                        }
                    )
                continue
            seen[slot] = translation

            if state.translation == translation:
                report.unchanged += 1
            else:
                old = state.translation
                state.translation = translation
                report.applied += 1
                report.applied_items.append(
                    {"key": item.key, "field": slot[1], "old": old, "new": translation}
                )
        return report

    def import_file(
        self,
        path: str,
        *,
        fmt: str = "auto",
        allow_language_mismatch: bool = False,
        dry_run: bool = False,
    ) -> ImportReport:
        """Load a CSV/JSON/YAML translation file and merge it into the project.

        With ``dry_run=True`` the project is not modified and a report for a
        copy of the project is returned.
        """
        from ..formats import load_translation_file

        payload = load_translation_file(
            path,
            fmt=fmt,
            target_language=self.target_language,
            source_language=self.source_language,
        )
        if dry_run:
            clone = LocalizationProject.from_dict(self.to_dict())
            return clone.merge_payload(
                payload,
                source=os.path.abspath(path),
                allow_language_mismatch=allow_language_mismatch,
            )
        return self.merge_payload(
            payload,
            source=os.path.abspath(path),
            allow_language_mismatch=allow_language_mismatch,
        )

    # ------------------------------------------------------------------
    # building
    # ------------------------------------------------------------------
    def translations_for_build(self) -> dict[str, dict[str, str]]:
        translations: dict[str, dict[str, str]] = {}
        for item in self.items:
            entry = {"title": self._translation_for(item.title), "description": ""}
            if item.desc is not None:
                entry["description"] = self._translation_for(item.desc)
            translations[item.key] = entry
        return translations

    @staticmethod
    def _translation_for(state: FieldState) -> str:
        if not state.translatable:
            return ""
        return state.translation

    def build(self, original_bytes: bytes, *, allow_legacy_conversion: bool = False) -> BuildResult:
        return apply_translations(
            original_bytes,
            self.translations_for_build(),
            target_language=self.target_language,
            source_language=self.source_language,
            allow_legacy_conversion=allow_legacy_conversion,
        )

    def check_against_schema(self, original_bytes: bytes) -> dict[str, Any]:
        """Compare project items and original texts with a schema binary."""
        digest = hashlib.sha256(original_bytes).hexdigest()
        checks: dict[str, Any] = {
            "schema_sha256": digest,
            "schema_sha256_matches": (not self.schema_sha256) or digest == self.schema_sha256,
            "schema_changed_since_extraction": bool(self.schema_sha256) and digest != self.schema_sha256,
            "missing_in_schema": [],
            "not_in_project": [],
            "original_mismatches": [],
            "app_id_matches": True,
        }
        try:
            schema = SteamSchema(parse_kv_binary(original_bytes))
        except KVParseError as exc:
            checks["schema_ok"] = False
            checks["schema_error"] = str(exc)
            return checks
        checks["schema_ok"] = True
        if self.app_id and schema.app_id and str(self.app_id) != str(schema.app_id):
            checks["app_id_matches"] = False
        schema_items = schema.item_map()
        for item in self.items:
            target = schema_items.get(item.key)
            if target is None:
                checks["missing_in_schema"].append(item.key)
                continue
            for field_name, state in item.fields():
                slot: TextSlot = getattr(target, "desc" if field_name == "description" else "title")
                if state.legacy:
                    continue
                current = slot.source_text(self.source_language)
                if state.original and current != state.original:
                    checks["original_mismatches"].append(
                        {"key": item.key, "field": field_name, "project": state.original, "schema": current}
                    )
        project_keys = {item.key for item in self.items}
        checks["not_in_project"] = [key for key in schema_items if key not in project_keys]
        return checks

    def build_with_report(
        self, original_bytes: bytes, *, allow_legacy_conversion: bool = False
    ) -> tuple[BuildResult, dict[str, Any]]:
        """Build the schema and return ``(BuildResult, json_friendly_report)``."""
        checks = self.check_against_schema(original_bytes)
        result = self.build(original_bytes, allow_legacy_conversion=allow_legacy_conversion)
        report = result.to_dict()
        report["project_checks"] = checks
        warnings = list(report["warnings"])
        errors = list(report.get("errors", []))
        ok = report["ok"]
        if not checks.get("app_id_matches", True):
            ok = False
            errors.append(f"App ID проекта ({self.app_id}) не совпадает с App ID схемы")
        if checks.get("schema_changed_since_extraction"):
            warnings.append(
                "Исходный файл схемы изменился после извлечения проекта (SHA-256 отличается). "
                "Проверьте список несовпадений оригинального текста."
            )
        if checks.get("missing_in_schema"):
            warnings.append(
                "В схеме не найдено элементов проекта: " + ", ".join(checks["missing_in_schema"][:10])
                + ("…" if len(checks["missing_in_schema"]) > 10 else "")
            )
        if checks.get("not_in_project"):
            warnings.append(
                "В схеме есть элементы, которых нет в проекте (они останутся без изменений): "
                + ", ".join(checks["not_in_project"][:10])
                + ("…" if len(checks["not_in_project"]) > 10 else "")
            )
        if checks.get("original_mismatches"):
            warnings.append(
                f"Оригинальный текст не совпадает с проектом в {len(checks['original_mismatches'])} полях "
                "(перевод всё равно применяется по стабильному ID)"
            )
        if ok and report.get("changed", 0) == 0:
            warnings.append(
                "Изменений нет: ни один перевод не отличается от текста, уже присутствующего в схеме"
            )
        report["ok"] = ok
        report["errors"] = errors
        report["warnings"] = warnings
        return result, report

    def build_report(self, original_bytes: bytes, *, allow_legacy_conversion: bool = False) -> dict[str, Any]:
        """Build and return a JSON-friendly report including schema cross-checks."""
        _result, report = self.build_with_report(original_bytes, allow_legacy_conversion=allow_legacy_conversion)
        return report
