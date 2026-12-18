"""CSV export/import for AchLocalizer.

Three CSV layouts are written and recognised on import:

* **flat** (default) – one row per localizable field::

      app_id,key,api_name,internal_id,field,source_language,target_language,
      original,translation,status,changed

  ``field`` is ``title`` or ``description``.  This layout is robust for
  multiline texts and partial edits: only the rows/columns that are present
  and non-empty are applied.
* **wide** – one row per achievement::

      app_id,key,api_name,internal_id,title_original,title_translation,
      title_status,description_original,description_translation,
      description_status,changed
* **SAL-compatible** import – files produced by PanVena's
  *SteamAchievementLocalizer* (``key,english,translation,<context>`` or its
  full language table), including the ``<API name>_opis`` description keys.

The importer tolerates UTF-8 with/without BOM, cp1251 and cp1252/latin-1
files, ``,`` / ``;`` / tab / ``|`` delimiters, extra columns, reordered rows
and columns, missing cells and different header casing.
"""

from __future__ import annotations

import codecs
import csv
import io
import os
from typing import Any, Iterable, Optional

from ..core.languages import LANGUAGE_ALIASES, normalize_language
from .model import FieldEdit, TranslationFormatError, TranslationPayload

__all__ = [
    "FLAT_COLUMNS",
    "WIDE_COLUMNS",
    "export_csv_flat",
    "export_csv_wide",
    "dumps_csv_flat",
    "dumps_csv_wide",
    "load_csv",
]

FLAT_COLUMNS = [
    "app_id",
    "key",
    "api_name",
    "internal_id",
    "field",
    "source_language",
    "target_language",
    "original",
    "translation",
    "status",
    "changed",
]

WIDE_COLUMNS = [
    "app_id",
    "key",
    "api_name",
    "internal_id",
    "title_original",
    "title_translation",
    "title_status",
    "description_original",
    "description_translation",
    "description_status",
    "changed",
]

ENCODINGS = ("utf-8-sig", "utf-8", "cp1251", "cp1252", "latin-1")


# ======================================================================
# export
# ======================================================================
def _write_csv_text(rows: list[list[str]]) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


def _save_text(path: str, text: str, encoding: str = "utf-8-sig") -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding=encoding, newline="") as fh:
        fh.write(text)
    os.replace(tmp, path)


def dumps_csv_flat(project: Any) -> str:
    rows: list[list[str]] = [list(FLAT_COLUMNS)]
    for item in project.items:
        for field_name, state in item.fields():
            rows.append(
                [
                    project.app_id,
                    item.key,
                    item.api_name,
                    item.internal_id,
                    field_name,
                    project.source_language,
                    project.target_language,
                    state.original,
                    state.translation,
                    state.status,
                    "yes" if state.changed else "no",
                ]
            )
    return _write_csv_text(rows)


def dumps_csv_wide(project: Any) -> str:
    rows: list[list[str]] = [list(WIDE_COLUMNS)]
    for item in project.items:
        title = item.title
        desc = item.desc
        rows.append(
            [
                project.app_id,
                item.key,
                item.api_name,
                item.internal_id,
                title.original,
                title.translation,
                title.status,
                desc.original if desc is not None else "",
                desc.translation if desc is not None else "",
                desc.status if desc is not None else "",
                "yes" if item.changed else "no",
            ]
        )
    return _write_csv_text(rows)


def export_csv_flat(project: Any, path: str) -> None:
    _save_text(path, dumps_csv_flat(project))


def export_csv_wide(project: Any, path: str) -> None:
    _save_text(path, dumps_csv_wide(project))


# ======================================================================
# import
# ======================================================================
def _decode_bytes(data: bytes) -> tuple[str, str]:
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig"), "utf-8-sig"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16"), "utf-16"
    for enc in ENCODINGS:
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace"), "latin-1"


def _norm_header(cell: str) -> str:
    return (
        cell.replace("\ufeff", "")
        .strip()
        .lower()
        .replace(" ", "_")
        .replace("-", "_")
        .replace(".", "_")
    )


def _delimiter_candidates(text: str) -> list[str]:
    header_line = ""
    for line in text.splitlines():
        if line.strip():
            header_line = line
            break
    if not header_line:
        return [","]
    counts: list[tuple[int, int, str]] = []
    for order, delim in enumerate([",", ";", "\t", "|"]):
        try:
            cols = len(next(csv.reader([header_line], delimiter=delim)))
        except csv.Error:
            cols = 1
        if cols > 1:
            counts.append((cols, -order, delim))
    if not counts:
        return [","]
    counts.sort(reverse=True)
    return [c[2] for c in counts]


def _lang_aliases(language: Optional[str]) -> list[str]:
    if not language:
        return []
    norm = normalize_language(language).lower()
    aliases = [norm]
    for alias, target in LANGUAGE_ALIASES.items():
        if target.lower() == norm and alias not in aliases:
            aliases.append(alias)
    extra = {
        "brazilian": ["pt_br", "ptbr", "brazilian_portuguese"],
        "latam": ["latam", "es_419"],
        "schinese": ["zh_cn", "zhcn", "sc_schinese"],
        "tchinese": ["zh_tw", "zhtw", "tc_schinese"],
        "koreana": ["ko_kr", "korean"],
        "portuguese": ["pt_pt"],
    }
    aliases.extend(extra.get(norm, []))
    seen: list[str] = []
    for a in aliases:
        if a not in seen:
            seen.append(a)
    return seen


def _find_col(header: list[str], candidates: Iterable[str]) -> Optional[int]:
    for name in candidates:
        if name in header:
            return header.index(name)
    return None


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


def _norm_field(value: str) -> str:
    return _FIELD_ALIASES.get((value or "").strip().lower(), (value or "").strip().lower() or "title")


def load_csv(
    path: str,
    *,
    target_language: Optional[str] = None,
    source_language: Optional[str] = None,
) -> TranslationPayload:
    """Parse a CSV translation file into a :class:`TranslationPayload`."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise TranslationFormatError(f"Не удалось прочитать CSV-файл: {exc}") from exc
    if not data.strip():
        raise TranslationFormatError("CSV-файл пуст")
    text, encoding = _decode_bytes(data)
    if "\x00" in text:
        raise TranslationFormatError("Файл не похож на текстовый CSV (содержит нулевые байты)")

    last_error: Optional[Exception] = None
    for delimiter in _delimiter_candidates(text):
        try:
            payload = _parse_csv_text(
                text,
                delimiter,
                encoding=encoding,
                target_language=target_language,
                source_language=source_language,
            )
        except TranslationFormatError as exc:
            last_error = exc
            continue
        if payload is not None:
            return payload
    if last_error is not None:
        raise last_error
    raise TranslationFormatError("Не удалось распознать структуру CSV-файла")


def _parse_csv_text(
    text: str,
    delimiter: str,
    *,
    encoding: str,
    target_language: Optional[str],
    source_language: Optional[str],
) -> Optional[TranslationPayload]:
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    numbered: list[tuple[int, list[str]]] = []
    try:
        for idx, row in enumerate(reader, start=1):
            if any(cell.strip() for cell in row):
                numbered.append((idx, row))
    except csv.Error as exc:
        raise TranslationFormatError(f"Ошибка чтения CSV: {exc}") from exc
    if not numbered:
        raise TranslationFormatError("CSV-файл не содержит данных")
    if len(numbered[0][1]) < 2:
        return None
    _header_row_no, header_row = numbered[0]
    header = [_norm_header(c) for c in header_row]
    data_rows = numbered[1:]

    tgt = _lang_aliases(target_language)
    src = _lang_aliases(source_language or "english")
    if "english" not in src:
        src.append("english")

    i_appid = _find_col(header, ["app_id", "appid", "application_id", "steam_appid", "game_id"])
    i_key = _find_col(header, ["key", "stable_id", "achievement_key", "achievement_id", "id"])
    i_api = _find_col(header, ["api_name", "apiname", "api", "achievement_api_name", "achievement_name", "name"])
    i_internal = _find_col(header, ["internal_id", "internal", "internal_path", "binary_path", "path"])
    if i_key is None and i_api is None and i_internal is None:
        # No recognisable identifier at all: try the next delimiter.
        return None
    if i_key is None:
        i_key = i_api
    if i_api is None:
        i_api = i_key
    i_field = _find_col(header, ["field", "field_name", "поле"])
    i_source_lang = _find_col(header, ["source_language", "source_lang", "src_lang", "source_locale"])
    i_target_lang = _find_col(header, ["target_language", "target_lang", "tgt_lang", "target_locale"])
    if i_target_lang is None:
        i_target_lang = _find_col(header, ["language", "lang", "locale"])
    i_status = _find_col(header, ["status", "статус"])
    i_changed = _find_col(header, ["changed", "изменено"])

    i_original = _find_col(header, ["original", "source_text", "source", "оригинал", "original_text"])
    if i_original is None:
        i_original = _find_col(header, src)
    i_translation = _find_col(header, ["translation", "translated", "target_text", "перевод", "translation_text"])
    if i_translation is None:
        i_translation = _find_col(header, [f"translation_{t}" for t in tgt] + [f"{t}_translation" for t in tgt] + tgt)

    # Wide layout columns.
    i_title_tr = _find_col(
        header,
        [f"title_{t}" for t in tgt]
        + [f"{t}_title" for t in tgt]
        + ["title_translation", "translation_title", "translated_title", "title_target", "title_translated"],
    )
    i_title_orig = _find_col(
        header,
        ["title_original", "original_title", "title_source", "title_english", "english_title", "source_title"],
    )
    i_desc_tr = _find_col(
        header,
        [f"description_{t}" for t in tgt]
        + [f"{t}_description" for t in tgt]
        + [f"desc_{t}" for t in tgt]
        + [f"{t}_desc" for t in tgt]
        + [
            "description_translation",
            "translation_description",
            "translated_description",
            "desc_translation",
            "description_target",
            "description_translated",
            "desc_translated",
        ],
    )
    i_desc_orig = _find_col(
        header,
        [
            "description_original",
            "original_description",
            "description_source",
            "desc_original",
            "original_desc",
            "description_english",
            "english_description",
            "source_description",
            "source_desc",
        ],
    )

    # Simple wide: key,title,description (translation columns without suffix).
    simple_title = None
    simple_desc = None
    if i_field is None and i_translation is None:
        if i_title_tr is None and i_desc_tr is None:
            simple_title = _find_col(header, ["title", "name"])
            simple_desc = _find_col(header, ["description", "desc"])
            if simple_title is not None or simple_desc is not None:
                i_title_tr = simple_title
                i_desc_tr = simple_desc
        elif i_title_tr is None:
            cand = _find_col(header, ["title", "name"])
            # "name" could be an API-name column, do not steal it
            if cand is not None and header[cand] == "title":
                i_title_tr = cand
        elif i_desc_tr is None:
            i_desc_tr = _find_col(header, ["description", "desc"])

    payload = TranslationPayload(format="unknown", encoding=encoding, columns=list(header_row))

    def cell(row: list[str], idx: Optional[int]) -> str:
        if idx is None or idx >= len(row):
            return ""
        return row[idx]

    # ------------------------------------------------------------------
    # layout selection
    # ------------------------------------------------------------------
    if i_field is None and i_translation is None and i_target_lang is None:
        # Maybe the language itself is the header of a language column but was
        # already used as target? handled above via tgt aliases.
        pass

    if i_field is not None:
        layout = "flat"
    elif i_title_tr is not None or i_desc_tr is not None or i_title_orig is not None or i_desc_orig is not None:
        layout = "wide"
    elif i_translation is not None:
        layout = "sal"
    else:
        # Last chance: header named exactly like the target language even if
        # not caught above (e.g. an unknown language key).
        if target_language:
            exact = (target_language or "").strip().lower()
            if exact in header:
                i_translation = header.index(exact)
                layout = "sal"
            else:
                raise TranslationFormatError(
                    f"В CSV-файле не найдена колонка перевода (translation или '{target_language}'). "
                    f"Колонки файла: {', '.join(header_row)}"
                )
        else:
            raise TranslationFormatError(
                "В CSV-файле не найдена колонка перевода (translation) и не указан язык перевода. "
                "Передайте --target (например, russian)."
            )
    payload.format = {"flat": "csv-flat", "wide": "csv-wide", "sal": "csv-sal"}[layout]

    app_ids: set[str] = set()
    target_langs: set[str] = set()
    source_langs: set[str] = set()
    empty_identity = 0

    for row_no, row in data_rows:
        app_id_cell = cell(row, i_appid).strip()
        if app_id_cell:
            app_ids.add(app_id_cell)
        if i_target_lang is not None:
            tl = cell(row, i_target_lang).strip()
            if tl:
                target_langs.add(tl)
        if i_source_lang is not None:
            sl = cell(row, i_source_lang).strip()
            if sl:
                source_langs.add(sl)

        if layout == "flat":
            key = cell(row, i_key).strip()
            api = cell(row, i_api).strip()
            internal = cell(row, i_internal).strip()
            if not (key or api or internal):
                empty_identity += 1
                continue
            field_raw = cell(row, i_field).strip()
            translation: Optional[str] = cell(row, i_translation) if i_translation is not None else None
            original = cell(row, i_original) if i_original is not None else None
            payload.edits.append(
                FieldEdit(
                    field=_norm_field(field_raw),
                    key=key,
                    api_name=api,
                    internal_id=internal,
                    translation=translation,
                    original=original,
                    row=row_no,
                    app_id=app_id_cell,
                )
            )
            if field_raw == "":
                payload.warnings.append(
                    f"Строка {row_no}: не указано поле (field), принято 'title'"
                )
        elif layout == "wide":
            key = cell(row, i_key).strip()
            api = cell(row, i_api).strip()
            internal = cell(row, i_internal).strip()
            if not (key or api or internal):
                empty_identity += 1
                continue
            for field_name, col_tr, col_orig in (
                ("title", i_title_tr, i_title_orig),
                ("description", i_desc_tr, i_desc_orig),
            ):
                if col_tr is None:
                    continue
                payload.edits.append(
                    FieldEdit(
                        field=field_name,
                        key=key,
                        api_name=api,
                        internal_id=internal,
                        translation=cell(row, col_tr),
                        original=cell(row, col_orig) if col_orig is not None else None,
                        row=row_no,
                        app_id=app_id_cell,
                    )
                )
        else:  # sal
            raw_key = cell(row, i_key).strip() or cell(row, i_api).strip()
            api = cell(row, i_api).strip()
            if not raw_key and not api:
                empty_identity += 1
                continue
            field = "title"
            base = raw_key
            if raw_key.endswith("_opis"):
                field = "description"
                base = raw_key[: -len("_opis")]
            api_base = api
            if api_base.endswith("_opis"):
                api_base = api_base[: -len("_opis")]
            payload.edits.append(
                FieldEdit(
                    field=field,
                    key=base,
                    api_name=api_base or base,
                    internal_id="",
                    translation=cell(row, i_translation) if i_translation is not None else None,
                    original=cell(row, i_original) if i_original is not None else None,
                    row=row_no,
                    app_id=app_id_cell,
                )
            )

    if empty_identity:
        payload.warnings.append(f"Пропущено строк без идентификатора достижения: {empty_identity}")
    if app_ids:
        payload.app_id = sorted(app_ids)[0]
        if len(app_ids) > 1:
            payload.warnings.append(
                "В файле встречается несколько App ID: " + ", ".join(sorted(app_ids))
            )
    if target_langs:
        payload.target_language = sorted(target_langs)[0]
        if len(target_langs) > 1:
            payload.warnings.append(
                "В файле встречается несколько языков перевода: " + ", ".join(sorted(target_langs))
            )
    if source_langs:
        payload.source_language = sorted(source_langs)[0]
    return payload
