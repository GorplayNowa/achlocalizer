"""Weblate adapter: Gettext PO export/import with stable msgctxt identifiers.

Stable IDs:
    achievement/<project key>/title
    achievement/<project key>/description
    group/<group id>/title

The source English text is stored in ``msgid`` and the translation in
``msgstr``; ``msgctxt`` is the stable identifier Weblate keeps when rows are
reordered.  PO is an officially supported Weblate format.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from ..core.languages import normalize_language
from ..formats.model import ImportReport, TranslationFormatError
from ..localization.project import LocalizationProject, ProjectItem

__all__ = [
    "WEBLATE_LANGUAGE_MAP",
    "weblate_code_for_language",
    "language_for_weblate_code",
    "field_stable_id",
    "project_to_po",
    "parse_po",
    "merge_po_into_project",
    "export_po_file",
    "import_po_file",
]

#: Weblate language codes -> Steam schema language keys.
WEBLATE_LANGUAGE_MAP: dict[str, str] = {
    "ru": "russian",
    "uk": "ukrainian",
    "de": "german",
    "fr": "french",
    "es": "spanish",
    "it": "italian",
    "pt": "portuguese",
    "pt-br": "brazilian",
    "pl": "polish",
    "cs": "czech",
    "da": "danish",
    "nl": "dutch",
    "fi": "finnish",
    "sv": "swedish",
    "no": "norwegian",
    "ro": "romanian",
    "hu": "hungarian",
    "el": "greek",
    "tr": "turkish",
    "bg": "bulgarian",
    "ar": "arabic",
    "he": "hebrew",
    "ja": "japanese",
    "ko": "koreana",
    "zh-cn": "schinese",
    "zh-hans": "schinese",
    "zh-tw": "tchinese",
    "zh-hant": "tchinese",
    "th": "thai",
    "vi": "vietnamese",
    "id": "indonesian",
    "en": "english",
    "latam": "latam",
}

_REVERSE_MAP = {v.lower(): k for k, v in WEBLATE_LANGUAGE_MAP.items()}


def weblate_code_for_language(language: str) -> str:
    """Convert a Steam language key (russian, german, ...) to a Weblate code (ru, de, ...)."""
    norm = normalize_language(language) or str(language).strip()
    return _REVERSE_MAP.get(norm.lower(), norm)


def language_for_weblate_code(code: str) -> str:
    """Convert a Weblate language code (ru, de, pt_BR, zh-Hans, ...) to a Steam key."""
    raw = str(code or "").strip().replace("_", "-").lower()
    if raw in WEBLATE_LANGUAGE_MAP:
        return WEBLATE_LANGUAGE_MAP[raw]
    base = raw.split("-")[0]
    if base in WEBLATE_LANGUAGE_MAP:
        return WEBLATE_LANGUAGE_MAP[base]
    return normalize_language(raw) or raw


def _group_id(item: ProjectItem) -> str:
    if item.internal_id and item.internal_id.startswith("groups/"):
        return item.internal_id.split("/", 1)[1]
    if item.key.startswith("__group__/"):
        return item.key.split("/", 1)[1]
    return item.key


def field_stable_id(item: ProjectItem, field_name: str) -> str:
    if item.kind == "group":
        return f"group/{_group_id(item)}/title"
    return f"achievement/{item.key}/{field_name}"


def _po_escape(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )


def _po_unquote(value: str) -> str:
    value = value.strip()
    if not (value.startswith('"') and value.endswith('"')):
        raise TranslationFormatError(f"Некорректная строка PO: {value!r}")
    body = value[1:-1]
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            mapping = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}
            if nxt in mapping:
                out.append(mapping[nxt])
            else:
                out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def project_to_po(project: LocalizationProject, *, weblate_language: Optional[str] = None) -> tuple[str, dict[str, Any]]:
    """Export a project to PO text.  Returns (text, stats)."""
    target = normalize_language(project.target_language) or project.target_language
    wl_language = weblate_language or weblate_code_for_language(target)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M%z")
    lines = [
        'msgid ""',
        'msgstr ""',
        f'"Project-Id-Version: {_po_escape(project.gamename or ("App " + str(project.app_id)))} ({project.app_id})\\n"',
        '"Report-Msgid-Bugs-To: \\n"',
        f'"POT-Creation-Date: {now}\\n"',
        f'"PO-Revision-Date: {now}\\n"',
        '"Last-Translator: \\n"',
        f'"Language: {wl_language}\\n"',
        '"Language-Team: \\n"',
        '"MIME-Version: 1.0\\n"',
        '"Content-Type: text/plain; charset=UTF-8\\n"',
        '"Content-Transfer-Encoding: 8bit\\n"',
        '"X-Generator: AchLocalizer 1.0.0\\n"',
        f'"X-AchLocalizer-App-ID: {project.app_id}\\n"',
        f'"X-AchLocalizer-Source-Language: {project.source_language}\\n"',
        f'"X-AchLocalizer-Target-Language: {target}\\n"',
        "",
    ]
    exported = 0
    skipped_empty_source = 0
    skipped_legacy = 0
    for item in project.items:
        for field_name, state in item.fields():
            if state.legacy:
                skipped_legacy += 1
                continue
            if not state.original:
                skipped_empty_source += 1
                continue
            stable_id = field_stable_id(item, field_name)
            context = f"{item.kind} {item.key} · {field_name}"
            translation = state.translation or ""
            lines.append(f"#. context: {context}")
            lines.append(f"#. stable-id: {stable_id}")
            lines.append(f"#: {stable_id}")
            lines.append(f'msgctxt "{_po_escape(stable_id)}"')
            lines.append(f'msgid "{_po_escape(state.original)}"')
            lines.append(f'msgstr "{_po_escape(translation)}"')
            lines.append("")
            exported += 1
    stats = {
        "app_id": project.app_id,
        "source_language": project.source_language,
        "target_language": target,
        "weblate_language": wl_language,
        "entries": exported,
        "skipped_empty_source": skipped_empty_source,
        "skipped_legacy": skipped_legacy,
    }
    return "\n".join(lines) + "\n", stats


@dataclass
class PoEntry:
    msgctxt: Optional[str] = None
    msgid: str = ""
    msgstr: str = ""
    comments: list[str] = field(default_factory=list)
    line: int = 0


def parse_po(text: str) -> tuple[dict[str, PoEntry], list[PoEntry]]:
    """Parse PO text.  Returns (header_entries_by_msgid, entries_with_context)."""
    entries: list[PoEntry] = []
    warnings: list[str] = []
    current: Optional[PoEntry] = None
    current_field: Optional[str] = None
    start_line = 0

    def flush() -> None:
        nonlocal current, current_field
        if current is not None and (current.msgctxt is not None or current.msgid or current.msgstr):
            entries.append(current)
        current = None
        current_field = None

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for number, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        if not line:
            flush()
            continue
        if line.startswith("#"):
            if current is None:
                current = PoEntry(line=number)
                start_line = number
            current.comments.append(line)
            continue
        if line.startswith("msgctxt "):
            if current is None:
                current = PoEntry(line=number)
            elif current.msgid or current.msgstr:
                flush()
                current = PoEntry(line=number)
            current.msgctxt = _po_unquote(line[len("msgctxt "):])
            current_field = "msgctxt"
            continue
        if line.startswith("msgid "):
            if current is None:
                current = PoEntry(line=number)
            elif current.msgstr or current.msgid:
                flush()
                current = PoEntry(line=number)
            current.msgid = _po_unquote(line[len("msgid "):])
            current_field = "msgid"
            continue
        if line.startswith("msgid_plural "):
            warnings.append(f"Строка {number}: msgid_plural не поддерживается (множественные формы пропущены)")
            current_field = None
            continue
        if line.startswith("msgstr "):
            if current is None:
                current = PoEntry(line=number)
            current.msgstr = _po_unquote(line[len("msgstr "):])
            current_field = "msgstr"
            continue
        if line.startswith("msgstr["):
            warnings.append(f"Строка {number}: множественные формы msgstr[] не поддерживаются")
            current_field = None
            continue
        if line.startswith('"'):
            if current is None:
                raise TranslationFormatError(f"Строка {number}: строка продолжения без поля PO")
            chunk = _po_unquote(line)
            if current_field == "msgid":
                current.msgid += chunk
            elif current_field == "msgstr":
                current.msgstr += chunk
            elif current_field == "msgctxt":
                current.msgctxt = (current.msgctxt or "") + chunk
            continue
        raise TranslationFormatError(f"Строка {number}: непонятная строка PO: {line[:80]!r}")
    flush()
    header: dict[str, PoEntry] = {}
    content: list[PoEntry] = []
    for entry in entries:
        if entry.msgctxt is None and entry.msgid == "":
            header[entry.msgstr] = entry
        else:
            content.append(entry)
    # stash warnings on the special dict-like attribute
    parse_po.last_warnings = warnings  # type: ignore[attr-defined]
    return header, content


def _parse_headers(header: dict[str, PoEntry]) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in header.keys():
        for line in raw.split("\n"):
            if ":" in line:
                key, value = line.split(":", 1)
                result[key.strip().lower()] = value.strip()
    return result


def _resolve_item(project: LocalizationProject, item_key: str, kind: str) -> Optional[ProjectItem]:
    item = project.item_by_key(item_key)
    if item is not None and item.kind == kind:
        return item
    resolved, reason = project.resolve(key=item_key, api_name=item_key)
    if resolved is not None and resolved.kind == kind:
        return resolved
    for candidate in project.items:
        if candidate.kind == kind and candidate.api_name == item_key:
            return candidate
        if kind == "group" and _group_id(candidate) == item_key:
            return candidate
    return None


def merge_po_into_project(
    project: LocalizationProject,
    po_text: str,
    *,
    source: str = "",
    force_language: bool = False,
) -> ImportReport:
    """Merge PO translations into a project by stable msgctxt IDs."""
    header, entries = parse_po(po_text)
    for warning in getattr(parse_po, "last_warnings", []):
        # warnings from this parse
        pass
    report = ImportReport(format="po", source=source, encoding="utf-8")
    for warning in getattr(parse_po, "last_warnings", []):
        report.add_warning(warning)
    headers = _parse_headers(header)
    po_app = headers.get("x-achlocalizer-app-id", "")
    if po_app and str(po_app) != str(project.app_id):
        report.add_error(f"App ID в PO ({po_app}) не совпадает с проектом ({project.app_id})")
    po_lang = headers.get("language", "")
    if po_lang:
        steam_lang = language_for_weblate_code(po_lang)
        if steam_lang.lower() != str(project.target_language).lower() and not force_language:
            report.add_error(
                f"Язык PO ({po_lang} → {steam_lang}) не совпадает с языком проекта ({project.target_language}); "
                "используйте --force-language только осознанно"
            )
    explicit_target = headers.get("x-achlocalizer-target-language", "")
    if explicit_target and explicit_target.lower() != str(project.target_language).lower() and not force_language:
        report.add_error(
            f"Целевой язык PO ({explicit_target}) не совпадает с языком проекта ({project.target_language})"
        )
    if not report.ok:
        return report
    report.rows_total = len(entries)
    report.edits_total = len(entries)
    seen: set[str] = set()
    for index, entry in enumerate(entries, 1):
        stable_id = entry.msgctxt or ""
        if not stable_id:
            report.unknown.append({"id": "", "reason": "missing_msgctxt", "msgid": entry.msgid})
            continue
        if stable_id in seen:
            report.duplicates += 1
            report.add_warning(f"Повторяющийся ID {stable_id}; использовано первое значение")
            continue
        seen.add(stable_id)
        field_name = ""
        kind = "achievement"
        item_key = ""
        if stable_id.startswith("achievement/") and stable_id.count("/") >= 2:
            rest = stable_id[len("achievement/"):]
            item_key, field_name = rest.rsplit("/", 1)
            if field_name not in ("title", "description"):
                report.unknown.append({"id": stable_id, "reason": "unknown_field", "msgid": entry.msgid})
                continue
        elif stable_id.startswith("group/") and stable_id.endswith("/title"):
            item_key = stable_id[len("group/"):-len("/title")]
            field_name = "title"
            kind = "group"
        else:
            report.unknown.append({"id": stable_id, "reason": "unknown_format", "msgid": entry.msgid})
            continue
        item = _resolve_item(project, item_key, kind)
        if item is None:
            report.unknown.append({"id": stable_id, "reason": "unknown_id", "msgid": entry.msgid})
            continue
        state = item.get_field(field_name)
        if state is None:
            report.unknown.append({"id": stable_id, "reason": "field_not_found", "msgid": entry.msgid})
            continue
        if state.legacy:
            report.skipped_unsupported += 1
            continue
        if not entry.msgstr.strip():
            report.skipped_empty += 1
            continue
        if entry.msgid != state.original:
            report.original_mismatches.append(
                {"id": stable_id, "po_msgid": entry.msgid, "project_original": state.original}
            )
        translation = entry.msgstr
        if state.translation == translation:
            report.unchanged += 1
            continue
        state.translation = translation
        report.applied += 1
        report.applied_items.append({"id": stable_id, "key": item.key, "field": field_name, "text": translation})
    if report.unknown:
        report.add_warning(f"Неизвестных идентификаторов: {len(report.unknown)} (пропущены)")
    if report.original_mismatches:
        report.add_warning(
            f"Исходный текст не совпал в {len(report.original_mismatches)} полях; перевод применён по стабильному ID"
        )
    return report


def export_po_file(project: LocalizationProject, path: str, *, weblate_language: Optional[str] = None) -> dict[str, Any]:
    text, stats = project_to_po(project, weblate_language=weblate_language)
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    stats = dict(stats)
    stats["path"] = os.path.abspath(path)
    return stats


def import_po_file(
    project: LocalizationProject,
    path: str,
    *,
    dry_run: bool = False,
    force_language: bool = False,
) -> ImportReport:
    try:
        text = open(path, "r", encoding="utf-8-sig").read()
    except OSError as exc:
        raise TranslationFormatError(f"Не удалось прочитать PO-файл {path}: {exc}") from exc
    report = merge_po_into_project(
        project,
        text,
        source=os.path.abspath(path),
        force_language=force_language,
    )
    return report
