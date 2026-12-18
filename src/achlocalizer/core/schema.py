"""Steam achievement schema model on top of the lossless KV tree.

A ``UserGameStatsSchema_<app_id>.bin`` file is a binary KeyValues document::

    <app_id>
        stats
            <stat id>                 e.g. "0"  (type ACHIEVEMENTS) or "266" (type 4)
                type                  "ACHIEVEMENTS" / "4" / "INT" / ...
                bits
                    <bit id>          e.g. "1"
                        name          "ACH.SURVIVE_CONTAINER_RIDE"   (API Name)
                        display
                            name      { english: "...", russian: "...", token: "...", ... }
                            desc      { english: "...", russian: "...", ... }
                            hidden    0
                            icon      "SURVIVE_CONTAINER_RIDE.jpg"
                            icon_gray "SURVIVE_CONTAINER_RIDE_BW.jpg"
                        ...           other fields (groupid, progress, psn_trophy, ...) are opaque
        groups                        (optional)
            <group id>
                name                  { english: "...", ... }
                order                 0
        version                       1108170007  (string or int32 depending on schema age)
        gamename                      "Portal 2"

Achievements are detected structurally: any ``stats/<id>/bits/<id>`` object
that has a string ``name`` and a ``display`` object containing ``name`` or
``desc`` localization data.  This covers both modern schemas (type
``ACHIEVEMENTS``) and older ones (type ``4``, as in Team Fortress 2).

Localization maps (``display/name``, ``display/desc``, group ``name``) are
``language code -> text`` objects.  The key ``token`` is a Steam localization
token, not a language, and is never treated as translatable.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Optional

from .kv import (
    KVEntry,
    KVFile,
    KVObject,
    KVType,
    KVValue,
    KVError,
    KVParseError,
    diff_kv,
    parse_kv_binary,
    serialize_kv_binary,
)

__all__ = [
    "SCHEMA_FILENAME_RE",
    "token_names",
    "is_language_key",
    "find_lang_entry",
    "TextSlot",
    "LegacyDisplayError",
    "Achievement",
    "GroupName",
    "SteamSchema",
    "ChangeRecord",
    "VerificationReport",
    "BuildResult",
    "apply_translations",
    "validate_bytes",
    "diff_schemas",
]

SCHEMA_FILENAME_RE = re.compile(r"^UserGameStatsSchema_(\d+)\.bin$", re.IGNORECASE)

#: Keys inside localization maps that are metadata, not languages.
NON_LANGUAGE_KEYS = frozenset({"token"})


def token_names() -> frozenset[str]:
    return NON_LANGUAGE_KEYS


def is_language_key(key: str) -> bool:
    return key.lower() not in NON_LANGUAGE_KEYS


def find_lang_entry(obj: KVObject, language: str) -> Optional[KVEntry]:
    """Find a language entry in a localization map.

    Exact match first, then a case-insensitive match (schemas contain both
    ``LATAM`` and ``latam``; Steam language codes are otherwise lowercase).
    """
    entry = obj.find(language)
    if entry is not None:
        return entry
    low = language.lower()
    for entry in obj.entries:
        if entry.key_text.lower() == low:
            return entry
    return None


class LegacyDisplayError(KVError):
    """Raised when writing to a legacy plain-string display field is not allowed."""


@dataclass
class TextSlot:
    """A localizable text position (achievement title/description or group name).

    ``kind`` describes how the schema stores the value:

    * ``"map"``           – a ``{language: text}`` object (the normal case);
    * ``"legacy_string"`` – a plain STRING (only a handful of old schemas,
      e.g. Spacewar app 480); adding a language requires an opt-in conversion;
    * ``"missing"``       – the field is absent and will be created on demand.
    """

    display_path: tuple[str, ...]
    field_key: str  # "name" or "desc"
    kind: str
    map_obj: Optional[KVObject] = None
    legacy_obj: Optional[KVObject] = None  # object that holds the field entry

    @property
    def map_path(self) -> tuple[str, ...]:
        return self.display_path + (self.field_key,)

    # ---- reading ------------------------------------------------------
    def entries(self) -> list[tuple[str, KVValue]]:
        if self.kind != "map" or self.map_obj is None:
            return []
        return [(e.key_text, e.value) for e in self.map_obj.entries]

    def languages(self) -> list[str]:
        """Language keys whose value is a string (metadata keys excluded)."""
        return [k for k, v in self.entries() if is_language_key(k) and v.type in (KVType.STRING, KVType.WIDESTRING)]

    def existing_text(self, language: str) -> Optional[str]:
        """Text currently stored for ``language`` or None when absent/non-string."""
        if self.kind == "legacy_string":
            if self.legacy_obj is None:
                return None
            entry = self.legacy_obj.find(self.field_key)
            if entry is None or entry.value.type not in (KVType.STRING, KVType.WIDESTRING):
                return None
            return entry.value.text
        if self.kind != "map" or self.map_obj is None:
            return None
        entry = find_lang_entry(self.map_obj, language)
        if entry is None or entry.value.type not in (KVType.STRING, KVType.WIDESTRING):
            return None
        return entry.value.text

    def has_language(self, language: str) -> bool:
        if self.kind != "map" or self.map_obj is None:
            return False
        return find_lang_entry(self.map_obj, language) is not None

    def source_text(self, source_language: str = "english") -> str:
        """Text of the source language, falling back to English, then ''."""
        if self.kind == "legacy_string":
            return self.existing_text(source_language) or ""
        if self.kind != "map" or self.map_obj is None:
            return ""
        text = self.existing_text(source_language)
        if text is None and source_language.lower() != "english":
            text = self.existing_text("english")
        return text or ""

    def is_editable_map(self) -> bool:
        return self.kind in ("map", "missing")

    # ---- writing ------------------------------------------------------
    def set_text(
        self,
        language: str,
        text: str,
        *,
        source_language: str = "english",
        allow_legacy_conversion: bool = False,
    ) -> str:
        """Store ``text`` for ``language``.

        An empty string means "no translation": nothing is changed and the
        original schema content is preserved.  Returns one of:
        ``unchanged``, ``updated``, ``replaced``, ``added``, ``converted``.
        """
        if text == "":
            return "unchanged"
        if "\x00" in text or "\x00" in language:
            raise KVError("Текст перевода содержит недопустимый символ NUL")

        if self.kind == "legacy_string":
            if not allow_legacy_conversion:
                raise LegacyDisplayError(
                    "Поле хранится как обычная строка без языковой карты; "
                    "запись возможна только с явным разрешением преобразования"
                )
            if self.legacy_obj is None:
                raise KVError("Внутренняя ошибка: отсутствует объект для legacy-строки")
            entry = self.legacy_obj.find(self.field_key)
            if entry is None:
                raise KVError("Внутренняя ошибка: отсутствует legacy-поле")
            old_text = entry.value.text
            if language.lower() == source_language.lower():
                entry.value.text = text
                return "updated"
            # Convert plain string into a localization map, keeping the old
            # text under the source language.
            new_obj = KVObject()
            if old_text != "":
                new_obj.append(source_language, KVValue.from_text(old_text))
            new_obj.append(language, KVValue.from_text(text))
            entry.value = KVValue.begin(new_obj)
            self.kind = "map"
            self.map_obj = new_obj
            return "converted"

        if self.kind == "missing":
            if self.legacy_obj is None:
                raise KVError("Внутренняя ошибка: отсутствует display-объект")
            new_obj = KVObject()
            new_obj.append(language, KVValue.from_text(text))
            self.legacy_obj.set_object_entry(self.field_key, new_obj)
            self.kind = "map"
            self.map_obj = new_obj
            return "added"

        assert self.map_obj is not None
        entry = find_lang_entry(self.map_obj, language)
        if entry is None:
            self.map_obj.append(language, KVValue.from_text(text))
            return "added"
        if entry.value.type == KVType.STRING:
            changed = entry.value.set_text_keep_raw_if_equal(text)
            return "updated" if changed else "unchanged"
        # A non-string value (real schemas contain stray INT32 junk such as
        # 1337 in language slots).  For the target language we replace it.
        entry.value = KVValue.from_text(text)
        return "replaced"


@dataclass
class Achievement:
    key: str
    api_name: str
    stat_id: str
    bit_id: str
    title: TextSlot
    desc: TextSlot
    hidden: Optional[int] = None
    icon: Optional[str] = None
    icon_gray: Optional[str] = None
    kind: str = "achievement"

    @property
    def source_path(self) -> tuple[str, ...]:
        return ("stats", self.stat_id, "bits", self.bit_id)


@dataclass
class GroupName:
    key: str
    group_id: str
    title: TextSlot
    kind: str = "group"

    @property
    def source_path(self) -> tuple[str, ...]:
        return ("groups", self.group_id)


SchemaItem = Achievement | GroupName


class SteamSchema:
    """Read-only view over a parsed schema with extracted localizable items."""

    def __init__(self, kv: KVFile, *, app_id: Optional[str] = None, path: Optional[str] = None):
        self.kv = kv
        self.path = path
        self.app_id = app_id or self._detect_app_id(path, kv)
        self.gamename: str = kv.root.get_text("gamename") or ""
        self.version: Optional[int | str] = self._read_version()
        stats = kv.root.get_object("stats")
        self._stats: Optional[KVObject] = stats
        self.stats_entries = len(stats.entries) if stats is not None else 0
        self.achievements: list[Achievement] = []
        self.groups: list[GroupName] = []
        self.warnings: list[str] = []
        self._extract()

    # ------------------------------------------------------------------
    @staticmethod
    def _detect_app_id(path: Optional[str], kv: KVFile) -> str:
        if path:
            m = SCHEMA_FILENAME_RE.match(os.path.basename(path))
            if m:
                return m.group(1)
        root_key = kv.root_key_text
        if root_key.isdigit():
            return root_key
        return ""

    def _read_version(self) -> Optional[int | str]:
        value = self.kv.root.get("version")
        if value is None:
            return None
        if value.type in (KVType.STRING, KVType.WIDESTRING):
            return value.text
        if value.type == KVType.INT32:
            return value.int_value
        return value.raw.hex() if value.raw else None

    # ------------------------------------------------------------------
    def _make_title_slot(self, display_path: tuple[str, ...], field_key: str, display_obj: KVObject) -> TextSlot:
        entry = display_obj.find(field_key)
        if entry is None:
            return TextSlot(display_path, field_key, "missing", legacy_obj=display_obj)
        if entry.value.type == KVType.BEGIN and entry.value.obj is not None:
            return TextSlot(display_path, field_key, "map", map_obj=entry.value.obj, legacy_obj=display_obj)
        return TextSlot(display_path, field_key, "legacy_string", legacy_obj=display_obj)

    def _extract(self) -> None:
        raw_achievements: list[tuple[str, str, str, KVObject, KVObject]] = []
        stats = self._stats
        if stats is not None:
            for stat_entry in stats.entries:
                if stat_entry.value.type != KVType.BEGIN or stat_entry.value.obj is None:
                    continue
                stat_id = stat_entry.key_text
                stat_obj = stat_entry.value.obj
                bits = stat_obj.get_object("bits")
                if bits is None:
                    continue
                for bit_entry in bits.entries:
                    if bit_entry.value.type != KVType.BEGIN or bit_entry.value.obj is None:
                        continue
                    bit_id = bit_entry.key_text
                    bit_obj = bit_entry.value.obj
                    name_value = bit_obj.get("name")
                    if name_value is None or name_value.type not in (KVType.STRING, KVType.WIDESTRING):
                        continue
                    display = bit_obj.get_object("display")
                    if display is None:
                        continue
                    name_entry = display.find("name")
                    desc_entry = display.find("desc")
                    has_text = False
                    for e in (name_entry, desc_entry):
                        if e is not None and (
                            e.value.type == KVType.STRING
                            or (e.value.type == KVType.BEGIN and e.value.obj is not None)
                        ):
                            has_text = True
                    if not has_text:
                        continue
                    raw_achievements.append((stat_id, bit_id, name_value.text, display, stat_obj))

        # Stable identifiers: API name when unique, otherwise disambiguated
        # with the binary path (stats/<stat>/bits/<bit>).
        name_counts: dict[str, int] = {}
        for _s, _b, api_name, _d, _o in raw_achievements:
            name_counts[api_name] = name_counts.get(api_name, 0) + 1
        used_keys: set[str] = set()
        for stat_id, bit_id, api_name, display, _stat_obj in raw_achievements:
            if api_name and name_counts[api_name] == 1:
                key = api_name
            else:
                base = api_name or "achievement"
                key = f"{base}#{stat_id}/{bit_id}"
            suffix = 2
            candidate = key
            while candidate in used_keys:
                candidate = f"{key}~{suffix}"
                suffix += 1
            key = candidate
            used_keys.add(key)

            display_path = ("stats", stat_id, "bits", bit_id, "display")
            title = self._make_title_slot(display_path, "name", display)
            desc = self._make_title_slot(display_path, "desc", display)
            hidden_v = display.get("hidden")
            hidden = hidden_v.int_value if hidden_v is not None else None
            icon = display.get("icon")
            icon_gray = display.get("icon_gray")
            self.achievements.append(
                Achievement(
                    key=key,
                    api_name=api_name,
                    stat_id=stat_id,
                    bit_id=bit_id,
                    title=title,
                    desc=desc,
                    hidden=hidden,
                    icon=icon.text if icon is not None and icon.type == KVType.STRING else None,
                    icon_gray=icon_gray.text if icon_gray is not None and icon_gray.type == KVType.STRING else None,
                )
            )

        groups = self.kv.root.get_object("groups")
        if groups is not None:
            for group_entry in groups.entries:
                if group_entry.value.type != KVType.BEGIN or group_entry.value.obj is None:
                    continue
                group_id = group_entry.key_text
                group_obj = group_entry.value.obj
                name_entry = group_obj.find("name")
                if name_entry is None:
                    continue
                if not (
                    name_entry.value.type in (KVType.STRING, KVType.WIDESTRING)
                    or (name_entry.value.type == KVType.BEGIN and name_entry.value.obj is not None)
                ):
                    continue
                slot = self._make_title_slot(("groups", group_id), "name", group_obj)
                self.groups.append(GroupName(key=f"__group__/{group_id}", group_id=group_id, title=slot))

        legacy = [a.key for a in self.achievements if a.title.kind == "legacy_string" or a.desc.kind == "legacy_string"]
        if legacy:
            self.warnings.append(
                f"Обнаружено достижений с legacy-полями (обычная строка вместо языковой карты): {len(legacy)}. "
                "Они доступны только для чтения, если не включено преобразование legacy-строк."
            )

    # ------------------------------------------------------------------
    @property
    def items(self) -> list[SchemaItem]:
        return [*self.achievements, *self.groups]

    def item_map(self) -> dict[str, SchemaItem]:
        return {item.key: item for item in self.items}

    def find_item(self, key: str) -> Optional[SchemaItem]:
        for item in self.items:
            if item.key == key:
                return item
        return None

    def all_slots(self) -> Iterator[tuple[SchemaItem, str, TextSlot]]:
        for ach in self.achievements:
            yield ach, "title", ach.title
            yield ach, "description", ach.desc
        for group in self.groups:
            yield group, "title", group.title

    def languages(self) -> dict[str, int]:
        """Language codes found in localization maps, with usage counts."""
        counts: dict[str, int] = {}
        for _item, _field, slot in self.all_slots():
            for lang in slot.languages():
                counts[lang] = counts.get(lang, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower())))

    def language_codes(self) -> list[str]:
        return list(self.languages().keys())

    def non_utf8_strings(self) -> list[dict[str, str]]:
        """All STRING values that are not valid UTF-8 (legacy encodings)."""
        result: list[dict[str, str]] = []
        stack: list[tuple[tuple[str, ...], KVObject]] = [((), self.kv.root)]
        while stack:
            path, obj = stack.pop()
            for entry in obj.entries:
                v = entry.value
                p = path + (entry.key_text,)
                if v.type == KVType.BEGIN and v.obj is not None:
                    stack.append((p, v.obj))
                elif v.type == KVType.STRING and v.raw is not None:
                    try:
                        v.raw.decode("utf-8")
                    except UnicodeDecodeError:
                        text, enc = v.text, v.encoding
                        result.append({"path": "/".join(p), "encoding": enc or "?", "text": text})
        return result

    def types_used(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        stack: list[KVObject] = [self.kv.root]
        while stack:
            obj = stack.pop()
            for entry in obj.entries:
                name = entry.value.type.name
                counts[name] = counts.get(name, 0) + 1
                if entry.value.obj is not None:
                    stack.append(entry.value.obj)
        return counts

    def summary(self) -> dict[str, Any]:
        legacy = sum(
            1
            for a in self.achievements
            if a.title.kind == "legacy_string" or a.desc.kind == "legacy_string"
        )
        return {
            "app_id": self.app_id,
            "gamename": self.gamename,
            "version": self.version,
            "path": self.path,
            "achievements": len(self.achievements),
            "groups": len(self.groups),
            "stats_entries": self.stats_entries,
            "languages": self.language_codes(),
            "types_used": self.types_used(),
            "legacy_display_achievements": legacy,
            "non_utf8_strings": len(self.non_utf8_strings()),
            "warnings": list(self.warnings),
        }


# ======================================================================
# Building / verification
# ======================================================================
@dataclass
class ChangeRecord:
    key: str
    field: str  # "title" | "description"
    action: str  # unchanged | updated | replaced | added | converted | skipped_legacy
    old_text: str
    new_text: str
    map_path: tuple[str, ...] = ()
    language: str = ""


@dataclass
class VerificationReport:
    ok: bool = True
    errors: list[str] = field(default_factory=list)
    diffs: list[dict[str, Any]] = field(default_factory=list)
    expected_changes: int = 0
    verified_changes: int = 0
    untouched_entries_identical: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "diffs": list(self.diffs),
            "expected_changes": self.expected_changes,
            "verified_changes": self.verified_changes,
            "untouched_entries_identical": self.untouched_entries_identical,
        }


@dataclass
class BuildResult:
    ok: bool
    data: Optional[bytes]
    app_id: str
    target_language: str
    source_language: str
    changes: list[ChangeRecord]
    verification: VerificationReport
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    unknown_keys: list[str] = field(default_factory=list)
    identical_to_original: bool = False

    def to_dict(self, *, include_data: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ok": self.ok,
            "app_id": self.app_id,
            "target_language": self.target_language,
            "source_language": self.source_language,
            "changed": sum(1 for c in self.changes if c.action not in ("unchanged", "skipped_legacy")),
            "added": sum(1 for c in self.changes if c.action in ("added", "converted")),
            "updated": sum(1 for c in self.changes if c.action in ("updated", "replaced")),
            "unchanged": sum(1 for c in self.changes if c.action == "unchanged"),
            "skipped_legacy": sum(1 for c in self.changes if c.action == "skipped_legacy"),
            "identical_to_original": self.identical_to_original,
            "size": len(self.data) if self.data is not None else None,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "unknown_keys": list(self.unknown_keys),
            "verification": self.verification.to_dict(),
            "changes": [
                {
                    "key": c.key,
                    "field": c.field,
                    "action": c.action,
                    "old": c.old_text,
                    "new": c.new_text,
                    "language": c.language,
                }
                for c in self.changes
                if c.action != "unchanged"
            ],
        }
        if include_data and self.data is not None:
            import base64

            d["data_base64"] = base64.b64encode(self.data).decode("ascii")
        return d


def _value_repr(v: Optional[KVValue]) -> Any:
    if v is None:
        return None
    if v.type == KVType.STRING:
        return {"type": "STRING", "text": v.text}
    if v.type == KVType.WIDESTRING:
        return {"type": "WIDESTRING", "text": v.text}
    if v.type == KVType.BEGIN:
        return {"type": "BEGIN", "entries": len(v.obj.entries) if v.obj else 0}
    return {"type": v.type.name, "raw": v.raw.hex() if v.raw else ""}


def _verify(
    original: KVFile,
    rebuilt: KVFile,
    expected: list[tuple[tuple[str, ...], str, str]],
) -> VerificationReport:
    """Check that ``rebuilt`` differs from ``original`` only in expected slots."""
    report = VerificationReport()
    diffs = diff_kv(original, rebuilt)
    report.diffs = [
        {"kind": d.kind, "path": "/".join(d.path), "old": _value_repr(d.old), "new": _value_repr(d.new)}
        for d in diffs
    ]
    report.expected_changes = len(expected)
    matched: set[int] = set()
    for d in diffs:
        path = d.path
        ok = False
        for idx, (map_path, language, text) in enumerate(expected):
            if idx in matched:
                continue
            if d.kind == "type" and d.new is not None and d.new.type == KVType.BEGIN and d.new.obj is not None:
                # Opt-in legacy conversion: a plain STRING became a language
                # map.  The single "type" diff at the field path is accepted
                # only if the new map contains the requested language with
                # exactly the expected text.
                if path == map_path:
                    entry = find_lang_entry(d.new.obj, language)
                    if (
                        entry is not None
                        and entry.value.type == KVType.STRING
                        and entry.value.raw == text.encode("utf-8")
                    ):
                        ok = True
                        matched.add(idx)
                        break
                continue
            if len(path) != len(map_path) + 1:
                continue
            if path[:-1] != map_path:
                continue
            if path[-1].lower() != language.lower():
                continue
            if d.kind in ("value", "type", "added") and d.new is not None:
                if d.new.type == KVType.STRING and d.new.raw == text.encode("utf-8"):
                    ok = True
                    matched.add(idx)
                    break
        if ok:
            report.verified_changes += 1
        else:
            report.ok = False
            report.errors.append(
                f"Неожиданное изменение вне разрешённых полей: {d.kind} по пути {'/'.join(path)}"
            )
    if len(matched) != len(expected):
        report.ok = False
        missing = len(expected) - len(matched)
        report.errors.append(f"Не подтверждено ожидаемых изменений: {missing} из {len(expected)}")
    if original.root_key != rebuilt.root_key:
        report.ok = False
        report.errors.append("Изменился корневой ключ документа")
    report.untouched_entries_identical = report.ok
    return report


def apply_translations(
    original_bytes: bytes,
    translations: dict[str, dict[str, str]] | dict[str, tuple[str, str]],
    *,
    target_language: str = "russian",
    source_language: str = "english",
    allow_legacy_conversion: bool = False,
) -> BuildResult:
    """Build a new schema from ``original_bytes`` plus translations.

    ``translations`` maps item key (achievement API name / group key) to
    either ``{"title": ..., "description": ...}`` or ``(title, description)``.

    Empty strings mean "no translation" and leave the schema untouched
    (including any pre-existing target-language text).  The rebuilt bytes are
    re-parsed and semantically diffed against the original; any difference
    outside the requested target-language strings fails the build.
    """
    warnings: list[str] = []
    errors: list[str] = []
    try:
        original_kv = parse_kv_binary(original_bytes)
    except KVParseError as exc:
        return BuildResult(
            ok=False,
            data=None,
            app_id="",
            target_language=target_language,
            source_language=source_language,
            changes=[],
            verification=VerificationReport(ok=False, errors=[str(exc)]),
            errors=[f"Исходный файл не является корректной бинарной схемой: {exc}"],
        )
    original_schema = SteamSchema(original_kv)
    warnings.extend(original_schema.warnings)

    # Work on a fresh parse so original_kv stays pristine for verification.
    working_kv = parse_kv_binary(original_bytes)
    working = SteamSchema(working_kv, app_id=original_schema.app_id)

    changes: list[ChangeRecord] = []
    expected: list[tuple[tuple[str, ...], str, str]] = []
    unknown: list[str] = []

    def norm(value: Any) -> tuple[str, str]:
        if value is None:
            return "", ""
        if isinstance(value, dict):
            t = value.get("title", value.get("name", "")) or ""
            d = value.get("description", value.get("desc", "")) or ""
            return str(t), str(d)
        t, d = value
        return (t or ""), (d or "")

    by_key = working.item_map()
    for raw_key in translations:
        if raw_key not in by_key:
            unknown.append(raw_key)

    for item in working.items:
        if item.key not in translations:
            continue
        title_text, desc_text = norm(translations[item.key])
        fields: list[tuple[str, TextSlot, str]] = [(f"title", item.title, title_text)]
        if isinstance(item, Achievement):
            fields.append(("description", item.desc, desc_text))
        for field_name, slot, text in fields:
            old = slot.existing_text(target_language)
            old_display = old if old is not None else ""
            map_path = slot.map_path
            try:
                action = slot.set_text(
                    target_language,
                    text,
                    source_language=source_language,
                    allow_legacy_conversion=allow_legacy_conversion,
                )
            except LegacyDisplayError:
                action = "skipped_legacy"
                warnings.append(
                    f"{item.key} ({field_name}): поле хранится как обычная строка, перевод не записан "
                    "(используйте --convert-legacy, чтобы преобразовать его в языковую карту)"
                )
            if action == "skipped_legacy":
                # If there was no text requested, it is simply unchanged.
                if text == "":
                    action = "unchanged"
                else:
                    changes.append(ChangeRecord(item.key, field_name, action, old_display, text, map_path, target_language))
                    continue
            if action in ("updated", "replaced", "added", "converted"):
                expected.append((map_path, target_language, text))
            changes.append(ChangeRecord(item.key, field_name, action, old_display, text if text else old_display, map_path, target_language))

    new_bytes = serialize_kv_binary(working_kv)
    try:
        rebuilt_kv = parse_kv_binary(new_bytes)
    except KVParseError as exc:
        errors.append(f"Повторное чтение собранного файла не удалось: {exc}")
        return BuildResult(
            ok=False,
            data=None,
            app_id=original_schema.app_id,
            target_language=target_language,
            source_language=source_language,
            changes=changes,
            verification=VerificationReport(ok=False, errors=list(errors)),
            errors=errors,
            warnings=warnings,
            unknown_keys=unknown,
        )

    verification = _verify(original_kv, rebuilt_kv, expected)
    if not verification.ok:
        errors.extend(verification.errors)

    identical = new_bytes == original_bytes
    # When nothing was requested and verification passed, the rebuild must be
    # byte-identical; a mismatch means our serializer is not lossless.
    if not expected and not identical:
        verification.ok = False
        verification.errors.append("При отсутствии изменений повторная сборка не совпала с оригиналом побайтово")
        errors.append(verification.errors[-1])

    return BuildResult(
        ok=verification.ok,
        data=new_bytes if verification.ok else None,
        app_id=original_schema.app_id,
        target_language=target_language,
        source_language=source_language,
        changes=changes,
        verification=verification,
        errors=errors,
        warnings=warnings,
        unknown_keys=unknown,
        identical_to_original=identical,
    )


def validate_bytes(data: bytes, *, path: Optional[str] = None, deep: bool = True) -> dict[str, Any]:
    """Parse and validate a schema binary; returns a JSON-friendly report."""
    result: dict[str, Any] = {"ok": False, "path": path, "size": len(data), "errors": [], "warnings": []}
    try:
        kv = parse_kv_binary(data)
    except KVParseError as exc:
        result["errors"].append(str(exc))
        return result
    try:
        schema = SteamSchema(kv, path=path)
    except Exception as exc:  # noqa: BLE001 - report, never crash on user files
        result["errors"].append(f"Не удалось разобрать структуру достижений: {exc}")
        return result
    summary = schema.summary()
    result.update(summary)
    result["ok"] = True
    result["warnings"] = list(schema.warnings)
    if not data.endswith(b"\x08\x08"):
        result["warnings"].append(
            "Файл не заканчивается двумя маркерами END (0x08 0x08) — как это делают файлы Steam; структура при этом корректна"
        )
    if schema.stats_entries == 0:
        result["warnings"].append("В схеме не найдено ни одной записи статистики (stats)")
    if deep:
        # Confirm lossless re-serialization on this exact input.
        rebuilt = serialize_kv_binary(kv)
        if rebuilt != data:
            result["ok"] = False
            result["errors"].append("Проверка потерь: повторная сериализация не совпадает с исходными байтами")
        result["lossless_roundtrip"] = rebuilt == data
    result["sha256"] = __import__("hashlib").sha256(data).hexdigest()
    return result


def diff_schemas(a_bytes: bytes, b_bytes: bytes) -> dict[str, Any]:
    """Semantic comparison of two schema binaries (for CLI ``diff``)."""
    a = SteamSchema(parse_kv_binary(a_bytes))
    b = SteamSchema(parse_kv_binary(b_bytes))
    a_items, b_items = a.item_map(), b.item_map()
    added = [k for k in b_items if k not in a_items]
    removed = [k for k in a_items if k not in b_items]
    changed: list[dict[str, Any]] = []
    for key in a_items:
        if key not in b_items:
            continue
        ia, ib = a_items[key], b_items[key]
        for field_name, sa, sb in (
            ("title", ia.title, ib.title),
            ("description", getattr(ia, "desc", None), getattr(ib, "desc", None)),
        ):
            if sa is None or sb is None:
                continue
            for lang in sorted(set(sa.languages()) | set(sb.languages())):
                ta, tb = sa.existing_text(lang), sb.existing_text(lang)
                if ta != tb:
                    changed.append({"key": key, "field": field_name, "language": lang, "old": ta, "new": tb})
    diffs = diff_kv(a.kv, b.kv)
    return {
        "ok": True,
        "a": {"app_id": a.app_id, "gamename": a.gamename, "achievements": len(a.achievements)},
        "b": {"app_id": b.app_id, "gamename": b.gamename, "achievements": len(b.achievements)},
        "added": added,
        "removed": removed,
        "changed": changed,
        "binary_equal": a_bytes == b_bytes,
        "raw_diff_count": len(diffs),
    }
