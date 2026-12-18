"""JSON export/import for AchLocalizer.

The native JSON document is the project format itself (see
``core``/``localization.project``).  The importer is deliberately liberal and
also accepts:

* ``{"items": [...]}`` / ``{"achievements": [...]}`` lists of items with
  ``title`` / ``description`` objects (or plain strings);
* ``{"items": {"ACH_NAME": {...}}}`` or ``{"translations": {...}}`` mappings;
* a flat mapping ``{"ACH_NAME": "Перевод", ...}``;
* a list of flat edits ``[{"key": ..., "field": "title", "translation": ...}]``.

Field objects may use ``translation`` (native), ``target`` or ``text`` for the
translation and ``original`` / ``source`` for the original text.
"""

from __future__ import annotations

import json
import os
from typing import Any, Optional

from .model import FieldEdit, TranslationFormatError, TranslationPayload

__all__ = ["export_json", "dumps_json", "load_json", "payload_from_data", "normalize_field"]

_FIELD_ALIASES = {
    "title": "title",
    "name": "title",
    "display_name": "title",
    "название": "title",
    "description": "description",
    "desc": "description",
    "display_desc": "description",
    "описание": "description",
}

_META_KEYS = {
    "format",
    "format_version",
    "app_id",
    "appid",
    "gamename",
    "game_name",
    "source_language",
    "target_language",
    "language",
    "source",
    "target",
    "schema_file",
    "schema_path",
    "schema_sha256",
    "schema_size",
    "stats",
    "version",
    "items",
    "achievements",
    "translations",
    "_comment",
    "comment",
}


def normalize_field(value: str) -> str:
    return _FIELD_ALIASES.get((value or "").strip().lower(), (value or "").strip().lower() or "title")


def _str_or_none(value: Any) -> Optional[str]:
    if value is None:
        return None
    return str(value)


def _edits_from_field(
    *,
    entry: dict,
    field_name: str,
    value: Any,
    row: int,
    app_id: str,
) -> FieldEdit:
    key = str(entry.get("key") or "").strip()
    api_name = str(entry.get("api_name") or entry.get("apiname") or "").strip()
    internal_id = str(entry.get("internal_id") or entry.get("internal") or "").strip()
    if not key and not api_name and not internal_id:
        key = str(entry.get("name") or "").strip()
    if isinstance(value, str):
        return FieldEdit(
            field=field_name,
            key=key,
            api_name=api_name,
            internal_id=internal_id,
            translation=value,
            original=None,
            row=row,
            app_id=app_id,
        )
    if isinstance(value, dict):
        translation: Optional[str]
        if "translation" in value:
            translation = _str_or_none(value.get("translation"))
        elif "target" in value:
            translation = _str_or_none(value.get("target"))
        elif "text" in value:
            translation = _str_or_none(value.get("text"))
        else:
            translation = None
        original = value.get("original")
        if original is None:
            original = value.get("source")
        return FieldEdit(
            field=field_name,
            key=key,
            api_name=api_name,
            internal_id=internal_id,
            translation=translation,
            original=_str_or_none(original),
            row=row,
            app_id=app_id,
        )
    if value is None:
        return FieldEdit(field=field_name, key=key, api_name=api_name, internal_id=internal_id, translation=None, row=row, app_id=app_id)
    # numbers / booleans are not valid translations for a text field
    return FieldEdit(field=field_name, key=key, api_name=api_name, internal_id=internal_id, translation=None, row=row, app_id=app_id)


def _edits_from_entry(entry: Any, row: int, app_id: str, fallback_key: str = "") -> list[FieldEdit]:
    if isinstance(entry, str):
        return [FieldEdit(field="title", key=fallback_key, api_name=fallback_key, translation=entry, row=row, app_id=app_id)]
    if not isinstance(entry, dict):
        return []
    if fallback_key:
        entry = dict(entry)
        if not entry.get("key") and not entry.get("api_name") and not entry.get("internal_id"):
            entry["key"] = fallback_key
            entry.setdefault("api_name", fallback_key)
    # Flat edit object?
    if "field" in entry and "title" not in entry and "description" not in entry and "desc" not in entry and "name" not in entry:
        translation = None
        for name in ("translation", "target", "text"):
            if name in entry:
                translation = _str_or_none(entry.get(name))
                break
        original = entry.get("original", entry.get("source"))
        return [
            FieldEdit(
                field=normalize_field(str(entry.get("field") or "title")),
                key=str(entry.get("key") or "").strip(),
                api_name=str(entry.get("api_name") or "").strip(),
                internal_id=str(entry.get("internal_id") or "").strip(),
                translation=translation,
                original=_str_or_none(original),
                row=row,
                app_id=app_id,
            )
        ]
    edits: list[FieldEdit] = []
    if "title" in entry:
        edits.append(_edits_from_field(entry=entry, field_name="title", value=entry["title"], row=row, app_id=app_id))
    elif "name" in entry and not isinstance(entry.get("name"), str):
        edits.append(_edits_from_field(entry=entry, field_name="title", value=entry["name"], row=row, app_id=app_id))
    if "description" in entry:
        edits.append(
            _edits_from_field(entry=entry, field_name="description", value=entry["description"], row=row, app_id=app_id)
        )
    elif "desc" in entry:
        edits.append(_edits_from_field(entry=entry, field_name="description", value=entry["desc"], row=row, app_id=app_id))
    return edits


def payload_from_data(data: Any, *, fmt: str) -> TranslationPayload:
    """Convert decoded JSON/YAML data into a :class:`TranslationPayload`."""
    payload = TranslationPayload(format=fmt)
    if isinstance(data, list):
        for idx, entry in enumerate(data, start=1):
            payload.edits.extend(_edits_from_entry(entry, idx, payload.app_id or ""))
        if not payload.edits:
            raise TranslationFormatError("Список в файле не содержит распознаваемых переводов")
        return payload
    if not isinstance(data, dict):
        raise TranslationFormatError(
            "Ожидается JSON/YAML-объект или список с переводами, получено: " + type(data).__name__
        )

    def meta(*names: str) -> Optional[Any]:
        for name in names:
            if name in data and data[name] not in (None, ""):
                return data[name]
        return None

    app_id = meta("app_id", "appid", "application_id", "steam_appid")
    if app_id is not None:
        payload.app_id = str(app_id).strip()
    gamename = meta("gamename", "game_name")
    if gamename is not None:
        payload.gamename = str(gamename)
    source_language = meta("source_language", "source_lang")
    if source_language is not None:
        payload.source_language = str(source_language)
    target_language = meta("target_language", "target_lang", "language", "target")
    if target_language is not None and isinstance(target_language, str):
        payload.target_language = target_language

    items: Any = None
    for name in ("items", "achievements", "translations"):
        if name in data:
            items = data[name]
            break

    if items is not None:
        if isinstance(items, list):
            for idx, entry in enumerate(items, start=1):
                prefix = f"{payload.app_id}" if payload.app_id else ""
                payload.edits.extend(_edits_from_entry(entry, idx, prefix))
            if not payload.edits and items:
                payload.warnings.append("В списке элементов не найдено ни одного перевода")
        elif isinstance(items, dict):
            rowno = 0
            for key, entry in items.items():
                rowno += 1
                payload.edits.extend(_edits_from_entry(entry, rowno, payload.app_id or "", fallback_key=str(key)))
        else:
            raise TranslationFormatError("Поле 'items' должно быть списком или объектом")
        return payload

    # Simple mapping {"ACH_NAME": "text"} or {"ACH_NAME": {"title": ..., "description": ...}}
    rowno = 0
    for key, entry in data.items():
        if not isinstance(key, str) or key.startswith("_") or key in _META_KEYS:
            continue
        rowno += 1
        payload.edits.extend(_edits_from_entry(entry, rowno, payload.app_id or "", fallback_key=key))
    if not payload.edits:
        raise TranslationFormatError(
            "В JSON/YAML-файле не найдено ни одного перевода (нет items/achievements и нет отображения ID → текст)"
        )
    return payload


def dumps_json(project: Any) -> str:
    return json.dumps(project.to_dict(), ensure_ascii=False, indent=2) + "\n"


def export_json(project: Any, path: str) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dumps_json(project))
    os.replace(tmp, path)


def load_json(path: str) -> TranslationPayload:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise TranslationFormatError(f"Не удалось прочитать JSON-файл: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise TranslationFormatError(f"Некорректный JSON: {exc}") from exc
    return payload_from_data(data, fmt="json")
