"""Translation file formats: CSV (flat/wide/SAL-compatible), JSON and YAML.

This package only converts between files and :class:`TranslationPayload` /
JSON-friendly dictionaries.  It does not modify schemas or projects.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from .csvfmt import (
    FLAT_COLUMNS,
    WIDE_COLUMNS,
    dumps_csv_flat,
    dumps_csv_wide,
    export_csv_flat,
    export_csv_wide,
    load_csv,
)
from .jsonfmt import dumps_json, export_json, load_json, payload_from_data
from .model import FieldEdit, ImportReport, TranslationFormatError, TranslationPayload
from .yamlfmt import dumps_yaml, export_yaml, load_yaml, yaml_available

__all__ = [
    "FLAT_COLUMNS",
    "WIDE_COLUMNS",
    "FieldEdit",
    "TranslationPayload",
    "ImportReport",
    "TranslationFormatError",
    "dumps_csv_flat",
    "dumps_csv_wide",
    "export_csv_flat",
    "export_csv_wide",
    "dumps_json",
    "export_json",
    "dumps_yaml",
    "export_yaml",
    "yaml_available",
    "load_csv",
    "load_json",
    "load_yaml",
    "load_translation_file",
    "export_document",
    "detect_format",
]


def detect_format(path: str, fmt: str = "auto") -> str:
    """Return ``csv``, ``json`` or ``yaml`` for a path/format hint."""
    f = (fmt or "auto").strip().lower()
    if f in ("yaml", "yml"):
        return "yaml"
    if f in ("csv", "json"):
        return f
    if f not in ("", "auto"):
        raise TranslationFormatError(f"Неизвестный формат файла: {fmt!r} (ожидается auto, csv, json или yaml)")
    ext = os.path.splitext(path)[1].lower()
    if ext in (".yaml", ".yml"):
        return "yaml"
    if ext == ".json":
        return "json"
    if ext in (".csv", ".tsv", ".txt"):
        return "csv"
    # Unknown extension: sniff content.
    try:
        with open(path, "rb") as fh:
            head = fh.read(512)
    except OSError:
        return "csv"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped[:1] in (b"{", b"["):
        return "json"
    return "csv"


def load_translation_file(
    path: str,
    *,
    fmt: str = "auto",
    target_language: Optional[str] = None,
    source_language: Optional[str] = None,
) -> TranslationPayload:
    """Load CSV/JSON/YAML translation file into a :class:`TranslationPayload`."""
    if not os.path.isfile(path):
        raise TranslationFormatError(f"Файл не найден: {path}")
    kind = detect_format(path, fmt)
    if kind == "csv":
        return load_csv(path, target_language=target_language, source_language=source_language)
    if kind == "json":
        return load_json(path)
    return load_yaml(path)


def export_document(project: Any, path: str, *, fmt: str = "auto", layout: str = "flat") -> str:
    """Export a project (or translation doc) to CSV/JSON/YAML.  Returns the format used."""
    kind = detect_format(path, fmt)
    if kind == "csv":
        if layout == "wide":
            export_csv_wide(project, path)
        elif layout == "flat":
            export_csv_flat(project, path)
        else:
            raise TranslationFormatError(f"Неизвестная раскладка CSV: {layout!r} (ожидается flat или wide)")
    elif kind == "json":
        export_json(project, path)
    else:
        export_yaml(project, path)
    return kind
