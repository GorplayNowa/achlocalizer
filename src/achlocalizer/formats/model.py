"""Format-independent representation of an imported translation file."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

__all__ = ["FieldEdit", "TranslationPayload", "ImportReport", "TranslationFormatError"]


class TranslationFormatError(ValueError):
    """Raised when a translation file cannot be recognized or parsed."""


@dataclass
class FieldEdit:
    """One requested change of a single field loaded from any translation file."""

    field: str  # "title" | "description"
    key: str = ""  # stable internal id (API name / group key)
    api_name: str = ""
    internal_id: str = ""  # e.g. stats/0/bits/1
    translation: Optional[str] = None  # None = column/field not present in the source file
    original: Optional[str] = None
    row: int = 0
    app_id: str = ""

    def identity(self) -> str:
        return self.internal_id or self.key or self.api_name or "?"


@dataclass
class TranslationPayload:
    """A parsed translation file (CSV, JSON or YAML)."""

    format: str = "unknown"  # csv-flat | csv-wide | csv-sal | json | yaml
    app_id: Optional[str] = None
    gamename: Optional[str] = None
    source_language: Optional[str] = None
    target_language: Optional[str] = None
    edits: list[FieldEdit] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    encoding: str = ""

    @property
    def rows_total(self) -> int:
        return len({(e.row) for e in self.edits}) if self.edits else 0


@dataclass
class ImportReport:
    """Result of merging a translation payload into a project."""

    ok: bool = True
    format: str = ""
    source: str = ""
    encoding: str = ""
    rows_total: int = 0
    edits_total: int = 0
    applied: int = 0
    unchanged: int = 0
    skipped_empty: int = 0
    skipped_missing: int = 0
    skipped_unsupported: int = 0
    duplicates: int = 0
    unknown: list[dict] = field(default_factory=list)
    conflicts: list[dict] = field(default_factory=list)
    original_mismatches: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    applied_items: list[dict] = field(default_factory=list)

    def add_warning(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def add_error(self, message: str) -> None:
        self.ok = False
        if message not in self.errors:
            self.errors.append(message)

    def merge(self, other: "ImportReport") -> None:
        """Accumulate counts and lists from another report (batch import)."""
        self.ok = self.ok and other.ok
        for name in (
            "rows_total",
            "edits_total",
            "applied",
            "unchanged",
            "skipped_empty",
            "skipped_missing",
            "skipped_unsupported",
            "duplicates",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        for name in ("unknown", "conflicts", "original_mismatches", "errors", "applied_items"):
            getattr(self, name).extend(getattr(other, name))
        for message in other.warnings:
            self.add_warning(message)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "format": self.format,
            "source": self.source,
            "encoding": self.encoding,
            "rows": self.rows_total,
            "edits": self.edits_total,
            "applied": self.applied,
            "unchanged": self.unchanged,
            "skipped_empty": self.skipped_empty,
            "skipped_missing": self.skipped_missing,
            "skipped_unsupported": self.skipped_unsupported,
            "duplicates_identical": self.duplicates,
            "unknown": self.unknown,
            "conflicts": self.conflicts,
            "original_mismatches": self.original_mismatches,
            "warnings": self.warnings,
            "errors": self.errors,
            "applied_items": self.applied_items,
        }
