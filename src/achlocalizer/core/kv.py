"""Valve KeyValues binary (KV_Binary) reader/writer.

This module knows nothing about Steam achievements or localization: it is a
lossless, ordered tree representation of the binary KeyValues format that
Steam uses for ``UserGameStatsSchema_<app_id>.bin`` files.

Design goals
------------
* **Byte-exact round trip.**  Every scalar keeps its original raw payload
  bytes, keys keep their raw bytes, object entries keep their original order
  and duplicates, and the trailing terminator bytes are stored verbatim.
  ``serialize(parse(data)) == data`` for every well-formed file.
* **No artificial limits.**  Strings are NUL-terminated UTF-8 byte sequences
  of any length (real schemas contain strings of 800+ bytes).  No 127/128
  byte cut-off, no fixed-size buffers.
* **Honest text decoding.**  Strings are decoded as UTF-8; if that fails the
  legacy fallback is Windows-1252 and finally Latin-1.  The original raw
  bytes are never replaced unless the text is actually edited, so stray
  non-UTF-8 bytes in untouched fields survive a rebuild unchanged.
* **All eight Valve types** are supported: BEGIN(0) STRING(1) INT32(2)
  FLOAT32(3) POINTER(4) WIDESTRING(5) COLOR(6) UINT64(7), END(8).

File layout (as observed in 1254 real schemas and in the wider Steam format)::

    00 <root key>\\0            BEGIN + root key (e.g. "620")
        <entry>...             entries of the root object
    08                         END of the root object
    08                         trailing list terminator (present in all
                               Steam-written schemas; optional on parse)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Iterable, Iterator, Optional, Union

__all__ = [
    "KVType",
    "KVError",
    "KVParseError",
    "KVStringCodec",
    "KVValue",
    "KVEntry",
    "KVObject",
    "KVFile",
    "parse_kv_binary",
    "serialize_kv_binary",
    "diff_kv",
    "KVDiff",
]


class KVType(IntEnum):
    BEGIN = 0
    STRING = 1
    INT32 = 2
    FLOAT32 = 3
    POINTER = 4
    WIDESTRING = 5
    COLOR = 6
    UINT64 = 7
    END = 8

    @property
    def fixed_size(self) -> Optional[int]:
        """Payload size in bytes for fixed-size types, else None."""
        if self in (KVType.INT32, KVType.FLOAT32, KVType.POINTER, KVType.COLOR):
            return 4
        if self == KVType.UINT64:
            return 8
        return None


class KVError(ValueError):
    """Base error for KeyValues operations."""


class KVParseError(KVError):
    """Raised when binary data is not a valid KeyValues document."""

    def __init__(self, message: str, offset: Optional[int] = None):
        self.offset = offset
        if offset is not None:
            message = f"{message} (at byte offset {offset})"
        super().__init__(message)


class KVStringCodec:
    """Text decoding rules for NUL-terminated KV strings.

    Steam writes UTF-8, but the corpus also contains at least one legacy
    Windows-1252 string (``UserGameStatsSchema_8850.bin``).  Decoding
    therefore never raises: UTF-8 first, then Windows-1252, then Latin-1.
    """

    FALLBACKS = ("utf-8", "cp1252", "latin-1")

    @staticmethod
    def decode(raw: bytes) -> tuple[str, str]:
        """Return ``(text, encoding)`` for raw string bytes (no terminator)."""
        for enc in KVStringCodec.FALLBACKS:
            try:
                return raw.decode(enc), enc
            except UnicodeDecodeError:
                continue
        # latin-1 never fails, this is unreachable but kept for clarity
        return raw.decode("latin-1", errors="replace"), "latin-1"

    @staticmethod
    def encode(text: str) -> bytes:
        """Encode user-provided text for storage in a KV STRING value.

        New text is always written as UTF-8 (no BOM).  Embedded NUL
        characters are rejected because strings are NUL-terminated on disk.
        """
        if "\x00" in text:
            raise KVError("Строка содержит символ NUL (\\x00), недопустимый в бинарной схеме")
        try:
            return text.encode("utf-8")
        except UnicodeEncodeError as exc:  # e.g. lone surrogates
            raise KVError(f"Текст не может быть закодирован в UTF-8: {exc}") from exc


@dataclass
class KVValue:
    """A single KeyValues value: either an object (BEGIN) or a scalar."""

    type: KVType
    raw: Optional[bytes] = None  # scalar payload, without terminator
    obj: Optional["KVObject"] = None  # set when type == BEGIN

    # ------------------------------------------------------------------
    # constructors
    # ------------------------------------------------------------------
    @classmethod
    def begin(cls, obj: Optional["KVObject"] = None) -> "KVValue":
        return cls(KVType.BEGIN, obj=obj if obj is not None else KVObject())

    @classmethod
    def string_raw(cls, raw: bytes) -> "KVValue":
        return cls(KVType.STRING, raw=raw)

    @classmethod
    def from_text(cls, text: str) -> "KVValue":
        return cls(KVType.STRING, raw=KVStringCodec.encode(text))

    @classmethod
    def from_bytes_fixed(cls, vtype: KVType, raw: bytes) -> "KVValue":
        size = vtype.fixed_size
        if size is None or len(raw) != size:
            raise KVError(f"Недопустимый размер значения для {vtype.name}: {len(raw)}")
        return cls(vtype, raw=raw)

    @classmethod
    def int32(cls, value: int) -> "KVValue":
        return cls(KVType.INT32, raw=int(value).to_bytes(4, "little", signed=True))

    @classmethod
    def uint64(cls, value: int) -> "KVValue":
        return cls(KVType.UINT64, raw=int(value).to_bytes(8, "little", signed=False))

    @classmethod
    def widestring_raw(cls, raw: bytes) -> "KVValue":
        return cls(KVType.WIDESTRING, raw=raw)

    @classmethod
    def widestring(cls, text: str) -> "KVValue":
        return cls(KVType.WIDESTRING, raw=text.encode("utf-16-le"))

    # ------------------------------------------------------------------
    # text helpers
    # ------------------------------------------------------------------
    @property
    def is_string(self) -> bool:
        return self.type == KVType.STRING

    @property
    def is_object(self) -> bool:
        return self.type == KVType.BEGIN

    @property
    def encoding(self) -> Optional[str]:
        if self.type == KVType.STRING and self.raw is not None:
            return KVStringCodec.decode(self.raw)[1]
        if self.type == KVType.WIDESTRING and self.raw is not None:
            return "utf-16-le"
        return None

    @property
    def text(self) -> str:
        """Decoded text for STRING / WIDESTRING values ('' for others)."""
        if self.type == KVType.STRING and self.raw is not None:
            return KVStringCodec.decode(self.raw)[0]
        if self.type == KVType.WIDESTRING and self.raw is not None:
            return self.raw.decode("utf-16-le", errors="replace")
        return ""

    @text.setter
    def text(self, value: str) -> None:
        if self.type == KVType.STRING:
            self.raw = KVStringCodec.encode(value)
        elif self.type == KVType.WIDESTRING:
            if "\x00" in value:
                raise KVError("Строка содержит символ NUL (\\x00)")
            self.raw = value.encode("utf-16-le")
        else:
            raise KVError(f"Значение типа {self.type.name} не является строкой")

    def set_text_keep_raw_if_equal(self, value: str) -> bool:
        """Set STRING text, keeping the old raw bytes when text is equal.

        Returns True when the value changed.
        """
        if self.type == KVType.STRING and self.text == value:
            return False
        self.text = value
        return True

    @property
    def int_value(self) -> Optional[int]:
        if self.type == KVType.INT32 and self.raw is not None:
            return int.from_bytes(self.raw, "little", signed=True)
        if self.type == KVType.UINT64 and self.raw is not None:
            return int.from_bytes(self.raw, "little", signed=False)
        return None

    @property
    def float_value(self) -> Optional[float]:
        import struct

        if self.type == KVType.FLOAT32 and self.raw is not None:
            return struct.unpack("<f", self.raw)[0]
        return None


def _key_bytes(key: Union[str, bytes]) -> bytes:
    if isinstance(key, bytes):
        return key
    try:
        raw = key.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise KVError(f"Ключ не может быть закодирован в UTF-8: {exc}") from exc
    if b"\x00" in raw:
        raise KVError("Ключ содержит символ NUL")
    return raw


@dataclass
class KVEntry:
    """One ``key -> value`` pair inside a KVObject."""

    key: bytes
    value: KVValue

    @property
    def key_text(self) -> str:
        return KVStringCodec.decode(self.key)[0]

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return f"KVEntry({self.key_text!r}, {self.value.type.name})"


class KVObject:
    """Ordered collection of KVEntry.  Duplicates and order are preserved."""

    __slots__ = ("entries",)

    def __init__(self, entries: Optional[Iterable[KVEntry]] = None):
        self.entries: list[KVEntry] = list(entries) if entries else []

    # -- lookup ---------------------------------------------------------
    def find(self, key: Union[str, bytes]) -> Optional[KVEntry]:
        kb = _key_bytes(key)
        for entry in self.entries:
            if entry.key == kb:
                return entry
        return None

    def find_all(self, key: Union[str, bytes]) -> list[KVEntry]:
        kb = _key_bytes(key)
        return [e for e in self.entries if e.key == kb]

    def get(self, key: Union[str, bytes], default: Optional[KVValue] = None) -> Optional[KVValue]:
        entry = self.find(key)
        return entry.value if entry is not None else default

    def get_object(self, key: Union[str, bytes]) -> Optional["KVObject"]:
        value = self.get(key)
        if value is not None and value.type == KVType.BEGIN:
            return value.obj
        return None

    def get_string(self, key: Union[str, bytes], default: Optional[str] = None) -> Optional[str]:
        value = self.get(key)
        if value is not None and value.type == KVType.STRING:
            return value.text
        return default

    def get_text(self, key: Union[str, bytes], default: Optional[str] = None) -> Optional[str]:
        """Text of a STRING or WIDESTRING value."""
        value = self.get(key)
        if value is not None and value.type in (KVType.STRING, KVType.WIDESTRING):
            return value.text
        return default

    def __contains__(self, key: Union[str, bytes]) -> bool:
        return self.find(key) is not None

    def __len__(self) -> int:
        return len(self.entries)

    def __iter__(self) -> Iterator[KVEntry]:
        return iter(self.entries)

    # -- mutation -------------------------------------------------------
    def append(self, key: Union[str, bytes], value: KVValue) -> KVEntry:
        entry = KVEntry(_key_bytes(key), value)
        self.entries.append(entry)
        return entry

    def set_string(self, key: Union[str, bytes], text: str) -> bool:
        """Set a STRING entry; append it when missing.  Returns True if changed."""
        kb = _key_bytes(key)
        entry = self.find(kb)
        if entry is None:
            self.append(kb, KVValue.from_text(text))
            return True
        if entry.value.type == KVType.STRING:
            return entry.value.set_text_keep_raw_if_equal(text)
        entry.value = KVValue.from_text(text)
        return True

    def set_object_entry(self, key: Union[str, bytes], obj: "KVObject") -> KVEntry:
        """Set key to a BEGIN object, replacing an existing entry or appending."""
        kb = _key_bytes(key)
        entry = self.find(kb)
        if entry is None:
            return self.append(kb, KVValue.begin(obj))
        entry.value = KVValue.begin(obj)
        return entry

    def remove(self, key: Union[str, bytes]) -> int:
        kb = _key_bytes(key)
        before = len(self.entries)
        self.entries = [e for e in self.entries if e.key != kb]
        return before - len(self.entries)

    def keys(self) -> list[str]:
        return [e.key_text for e in self.entries]


@dataclass
class KVFile:
    """Root document: root key, root object and trailing bytes (terminator)."""

    root_key: bytes
    root: KVObject
    trailer: bytes = b"\x08"

    @property
    def root_key_text(self) -> str:
        return KVStringCodec.decode(self.root_key)[0]


# ----------------------------------------------------------------------
# parsing
# ----------------------------------------------------------------------
_FIXED_SIZES = {KVType.INT32: 4, KVType.FLOAT32: 4, KVType.POINTER: 4, KVType.COLOR: 4, KVType.UINT64: 8}


def _read_cstr(data: bytes, pos: int, limit: int, what: str) -> tuple[bytes, int]:
    """Read a NUL-terminated byte string starting at pos.

    ``bytes.find`` is used with explicit bounds so the remainder of the file
    is never copied (copying would make parsing quadratic on large schemas).
    """
    end = data.find(b"\x00", pos, limit)
    if end < 0:
        raise KVParseError(f"Незавершённая строка ({what}): достигнут конец файла", pos)
    return data[pos:end], end + 1


def _read_wide(data: bytes, pos: int, limit: int, what: str) -> tuple[bytes, int]:
    """Read a UTF-16LE NUL-terminated string starting at pos (2-byte NUL).

    The terminator is searched 2 bytes at a time so that a single 0x00 byte
    inside a code unit is not mistaken for the end of the string.
    """
    cur = pos
    while cur + 1 < limit:
        nxt = data.find(b"\x00\x00", cur, limit)
        if nxt < 0:
            break
        if (nxt - pos) % 2 == 0:
            return data[pos:nxt], nxt + 2
        cur = nxt + 1
    raise KVParseError(f"Незавершённая широкая строка ({what}): достигнут конец файла", pos)


def parse_kv_binary(data: bytes, *, max_depth: int = 256) -> KVFile:
    """Parse binary KeyValues data into a KVFile.

    Raises KVParseError on malformed input.  Never modifies ``data``.
    """
    if isinstance(data, memoryview):
        data = data.tobytes()
    elif isinstance(data, bytearray):
        data = bytes(data)
    if not isinstance(data, bytes):
        raise TypeError("parse_kv_binary ожидает bytes")
    total = len(data)
    if total < 2:
        raise KVParseError("Файл слишком мал для бинарной схемы KeyValues", 0)

    pos = 0
    tag = data[pos]
    pos += 1
    if tag != KVType.BEGIN:
        raise KVParseError(
            f"Ожидался маркер BEGIN (0x00), получен 0x{tag:02x}. Файл не является бинарной схемой KeyValues",
            0,
        )
    root_key, pos = _read_cstr(data, pos, total, "корневой ключ")
    root = KVObject()
    stack: list[KVObject] = [root]
    while stack:
        if pos >= total:
            raise KVParseError("Неожиданный конец файла: не хватает закрывающих маркеров END", pos)
        tag = data[pos]
        pos += 1
        if tag == KVType.END:
            stack.pop()
            continue
        try:
            vtype = KVType(tag)
        except ValueError:
            raise KVParseError(f"Неизвестный тип значения 0x{tag:02x} в KeyValues", pos - 1) from None
        key, pos = _read_cstr(data, pos, total, "ключ")

        parent = stack[-1]
        if vtype == KVType.BEGIN:
            if len(stack) > max_depth:
                raise KVParseError("Превышена максимальная глубина вложенности объектов", pos)
            child = KVObject()
            parent.entries.append(KVEntry(key, KVValue(KVType.BEGIN, obj=child)))
            stack.append(child)
        elif vtype == KVType.STRING:
            raw, pos = _read_cstr(data, pos, total, "строковое значение")
            parent.entries.append(KVEntry(key, KVValue(KVType.STRING, raw=raw)))
        elif vtype == KVType.WIDESTRING:
            raw, pos = _read_wide(data, pos, total, "широкое строковое значение")
            parent.entries.append(KVEntry(key, KVValue(KVType.WIDESTRING, raw=raw)))
        else:
            size = _FIXED_SIZES[vtype]
            if pos + size > total:
                raise KVParseError(
                    f"Обрыв значения типа {vtype.name}: нужно {size} байт, осталось {total - pos}", pos
                )
            raw = data[pos : pos + size]
            pos += size
            parent.entries.append(KVEntry(key, KVValue(vtype, raw=raw)))

    trailer = data[pos:total]
    if trailer not in (b"", b"\x08"):
        raise KVParseError(
            "Неожиданные данные после закрытия корневого объекта "
            f"({len(trailer)} байт). Структура файла не распознана",
            pos,
        )
    return KVFile(root_key=root_key, root=root, trailer=trailer)


# ----------------------------------------------------------------------
# serialization
# ----------------------------------------------------------------------
def serialize_kv_binary(doc: KVFile) -> bytes:
    """Serialize a KVFile back to binary KeyValues."""
    out = bytearray()
    out.append(KVType.BEGIN)
    out += doc.root_key
    out.append(0)
    stack: list[tuple[KVObject, int]] = [(doc.root, 0)]
    string_payload = {
        KVType.INT32: 4,
        KVType.FLOAT32: 4,
        KVType.POINTER: 4,
        KVType.COLOR: 4,
        KVType.UINT64: 8,
    }
    while stack:
        obj, idx = stack[-1]
        if idx < len(obj.entries):
            stack[-1] = (obj, idx + 1)
            entry = obj.entries[idx]
            value = entry.value
            vtype = value.type
            if b"\x00" in entry.key:
                raise KVError(f"Ключ содержит NUL: {entry.key!r}")
            out.append(int(vtype))
            out += entry.key
            out.append(0)
            if vtype == KVType.BEGIN:
                if value.obj is None:
                    raise KVError(f"Пустой объект для ключа {entry.key_text!r}")
                stack.append((value.obj, 0))
            elif vtype == KVType.STRING:
                raw = value.raw or b""
                if b"\x00" in raw:
                    raise KVError(f"Строковое значение ключа {entry.key_text!r} содержит NUL")
                out += raw
                out.append(0)
            elif vtype == KVType.WIDESTRING:
                raw = value.raw or b""
                if len(raw) % 2:
                    raise KVError("Длина WIDESTRING должна быть чётной")
                if raw.endswith(b"\x00\x00"):
                    raise KVError("WIDESTRING не должен содержать завершающий NUL")
                out += raw
                out += b"\x00\x00"
            else:
                size = string_payload[vtype]
                raw = value.raw
                if raw is None or len(raw) != size:
                    raise KVError(
                        f"Значение типа {vtype.name} для ключа {entry.key_text!r} должно быть {size} байт"
                    )
                out += raw
        else:
            out.append(KVType.END)
            stack.pop()
    out += doc.trailer
    return bytes(out)


# ----------------------------------------------------------------------
# semantic diff
# ----------------------------------------------------------------------
@dataclass
class KVDiff:
    """One difference between two KV documents.

    ``kind`` is one of:
      * ``value``  – scalar value changed at an existing path
      * ``added``  – entry added to an object (``parent_path``)
      * ``removed``– entry removed from an object (``parent_path``)
      * ``type``   – value type changed at an existing path
      * ``reordered`` – same entries but different order inside an object
    ``path`` is the full path (parent path + key) for value/type changes and
    the path of the entry for added/removed.
    """

    kind: str
    path: tuple[str, ...]
    old: Optional[KVValue] = None
    new: Optional[KVValue] = None
    index: int = 0


def _short(path: tuple[str, ...]) -> str:
    return "/".join(path)


def diff_kv(a: KVFile, b: KVFile) -> list[KVDiff]:
    """Compute a semantic diff between two KV documents.

    Objects are compared entry-by-entry in order.  When an object contains
    duplicate keys, entries are matched positionally among equal keys.
    """
    diffs: list[KVDiff] = []
    if a.root_key != b.root_key:
        diffs.append(KVDiff("value", ("<root_key>",), KVValue.string_raw(a.root_key), KVValue.string_raw(b.root_key)))
    if a.trailer != b.trailer:
        diffs.append(KVDiff("value", ("<trailer>",)))

    def compare_objects(path: tuple[str, ...], oa: KVObject, ob: KVObject) -> None:
        if len(oa.entries) != len(ob.entries):
            # Describe the difference precisely via key sequences, then still
            # compare the common part so callers get actionable details.
            pass
        # Fast path: identical raw structure?
        i = j = 0
        n_a, n_b = len(oa.entries), len(ob.entries)
        while i < n_a or j < n_b:
            if i < n_a and j < n_b:
                ea, eb = oa.entries[i], ob.entries[j]
                if ea.key == eb.key:
                    va, vb = ea.value, eb.value
                    p = path + (ea.key_text,)
                    if va.type != vb.type:
                        diffs.append(KVDiff("type", p, va, vb, i))
                    elif va.type == KVType.BEGIN:
                        compare_objects(p, va.obj, vb.obj)  # type: ignore[arg-type]
                    else:
                        if va.raw != vb.raw:
                            diffs.append(KVDiff("value", p, va, vb, i))
                    i += 1
                    j += 1
                    continue
                # keys differ: is ea.key present later in ob, or eb.key later in oa?
                if any(e.key == ea.key for e in ob.entries[j + 1 :]):
                    diffs.append(KVDiff("added", path + (eb.key_text,), None, eb.value, j))
                    j += 1
                    continue
                if any(e.key == eb.key for e in oa.entries[i + 1 :]):
                    diffs.append(KVDiff("removed", path + (ea.key_text,), ea.value, None, i))
                    i += 1
                    continue
                # same position, different key: treat as value change of key + value
                p = path + (ea.key_text,)
                diffs.append(KVDiff("removed", p, ea.value, None, i))
                diffs.append(KVDiff("added", path + (eb.key_text,), None, eb.value, j))
                i += 1
                j += 1
            elif i < n_a:
                ea = oa.entries[i]
                diffs.append(KVDiff("removed", path + (ea.key_text,), ea.value, None, i))
                i += 1
            else:
                eb = ob.entries[j]
                diffs.append(KVDiff("added", path + (eb.key_text,), None, eb.value, j))
                j += 1

    compare_objects((), a.root, b.root)
    return diffs
