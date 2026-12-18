"""Shared translation catalog (AchLocalizer catalog v1).

The catalog is a static tree published from a GitHub repository (GitHub Pages):

``index.json``
    Generated summary: format, version, entries with ``app_id``, game name,
    language, version, relative path and SHA-256 of every translation file.

``games/<app_id>/<language>.json``
    One translation per file.  Only translated strings are stored, keyed by
    stable project keys (achievement API names / group keys).  No original
    game text and no built ``.bin`` schemas are distributed, so every client
    rebuilds the schema locally from the user's own Steam schema using the
    lossless engine.

The module is Qt-free and has no third-party dependencies beyond the core
project.  Network access is isolated in :class:`CatalogClient` and can be
replaced with an injected ``fetcher`` for tests.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional

from .core.backup import atomic_write, sha256_bytes
from .core.kv import KVParseError, parse_kv_binary
from .core.languages import normalize_language
from .core.schema import BuildResult, SteamSchema, VerificationReport, apply_translations
from .localization.project import LocalizationProject

__all__ = [
    "TRANSLATION_FORMAT",
    "CATALOG_FORMAT",
    "FORMAT_VERSION",
    "DEFAULT_CATALOG_URL",
    "CatalogError",
    "default_catalog_cache_dir",
    "default_catalog_url",
    "normalize_translation",
    "translation_from_project",
    "translation_entries_for_build",
    "build_from_translation",
    "load_translation_file",
    "write_translation_file",
    "build_catalog_index",
    "write_catalog_index",
    "CatalogClient",
    "CATALOG_PUBLIC_KEY_HEX",
    "verify_index_signature",
    "check_moderated_text",
]

TRANSLATION_FORMAT = "achlocalizer-translation"
CATALOG_FORMAT = "achlocalizer-catalog"
FORMAT_VERSION = 1

#: Placeholder for the public GitHub Pages catalog.  Override with
#: ``ACHLOC_CATALOG_URL`` or the CLI ``--catalog-url`` option.
DEFAULT_CATALOG_URL = "https://gorplaynowa.github.io/achlocalizer-catalog/v1/index.json"

_ENV_CATALOG_URL = ("ACHLOC_CATALOG_URL", "ACHLOC_CATALOG_URL")
_ENV_CACHE_DIR = ("ACHLOC_CATALOG_CACHE", "ACHLOC_CATALOG_CACHE")


class CatalogError(ValueError):
    """Invalid catalog/translation data or a catalog network/cache error."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


CATALOG_PUBLIC_KEY_HEX = "aa2121d05bb42bc0af7283936994c3d8f1c43300576bb635391e4fe9d49ad970"
OFFICIAL_CATALOG_PREFIX = "https://gorplaynowa.github.io/achlocalizer-catalog/"

_TAG_RE = re.compile(r"<\s*/?\s*[a-zA-Z!][^>]*>")
_SCRIPT_URI_RE = re.compile(r"(?i)(javascript|vbscript)\s*:|data\s*:\s*text/html")
_URL_RE = re.compile(r"(?i)https?://|www\.")
_FORBIDDEN_CHARS = set("\u200b\u200c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064\u2066\u2067\u2068\u2069\ufeff\u00ad")


def check_moderated_text(value: str, field: str, *, max_len: int) -> None:
    """Reject text that could spoof the UI, inject markup/scripts or bloat a catalog."""
    if len(value) > max_len:
        raise CatalogError(f"Поле {field} слишком длинное ({len(value)} > {max_len} символов)")
    for ch in value:
        code = ord(ch)
        if (code < 32 and ch not in "\n\t") or 0x7F <= code <= 0x9F:
            raise CatalogError(f"Поле {field} содержит управляющий символ U+{code:04X}")
        if ch in _FORBIDDEN_CHARS:
            raise CatalogError(f"Поле {field} содержит невидимый/направляющий символ U+{code:04X}")
    if _TAG_RE.search(value):
        raise CatalogError(f"Поле {field} содержит HTML-подобную разметку")
    if _SCRIPT_URI_RE.search(value):
        raise CatalogError(f"Поле {field} содержит опасную ссылку (javascript:/data:text/html)")


def moderation_warnings(value: str) -> list[str]:
    """Non-blocking hints for reviewers: translations containing external links."""
    return ["содержит внешнюю ссылку — проверьте вручную"] if _URL_RE.search(value) else []


def verify_index_signature(index_bytes: bytes, signature_text: str, public_key_hex: str = CATALOG_PUBLIC_KEY_HEX) -> bool:
    """Verify Ed25519 signature (base64) over the raw index bytes."""
    from .core.ed25519 import verify

    try:
        signature = base64.b64decode(signature_text.strip(), validate=True)
        public = bytes.fromhex(public_key_hex)
    except (ValueError, TypeError):
        return False
    return len(signature) == 64 and verify(public, index_bytes, signature)


def default_catalog_url() -> str:
    for name in _ENV_CATALOG_URL:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return DEFAULT_CATALOG_URL


def default_catalog_cache_dir() -> str:
    for name in _ENV_CACHE_DIR:
        value = (os.environ.get(name) or "").strip()
        if value:
            return os.path.abspath(os.path.expanduser(value))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AchLocalizer", "catalog")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "achlocalizer", "catalog")


# ======================================================================
# translation.json validation and creation
# ======================================================================
def _require_text(value: Any, name: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise CatalogError(f"Поле {name} должно быть строкой")
    if not allow_empty and not value.strip():
        raise CatalogError(f"Поле {name} не должно быть пустым")
    if "\x00" in value:
        raise CatalogError(f"Поле {name} содержит недопустимый символ NUL")
    return value


def _normalize_app_id(value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    text = str(value or "").strip()
    if not text.isdigit() or len(text) > 12:
        raise CatalogError(f"Некорректный App ID: {value!r}")
    return text


def normalize_translation(
    data: Any,
    *,
    expected_app_id: Optional[str] = None,
    expected_language: Optional[str] = None,
) -> dict[str, Any]:
    """Validate a ``translation.json`` document and return its canonical form."""
    if not isinstance(data, dict):
        raise CatalogError("Файл перевода должен быть JSON-объектом")
    fmt = data.get("format")
    if fmt != TRANSLATION_FORMAT:
        raise CatalogError(f"Неизвестный формат перевода: {fmt!r} (ожидается {TRANSLATION_FORMAT!r})")
    version = data.get("format_version")
    if version != FORMAT_VERSION:
        raise CatalogError(f"Неподдерживаемая версия формата перевода: {version!r}")
    app_id = _normalize_app_id(data.get("app_id"))
    if expected_app_id is not None and app_id != _normalize_app_id(expected_app_id):
        raise CatalogError(f"App ID перевода ({app_id}) не совпадает с ожидаемым ({expected_app_id})")
    language_raw = _require_text(data.get("language"), "language")
    language = normalize_language(language_raw)
    if not language or language == "token":
        raise CatalogError(f"Некорректный язык перевода: {language_raw!r}")
    if expected_language is not None:
        expected = normalize_language(expected_language)
        if expected and language != expected:
            raise CatalogError(f"Язык перевода ({language}) не совпадает с ожидаемым ({expected})")
    game = _require_text(data.get("game", data.get("gamename", "")), "game")
    check_moderated_text(game, "game", max_len=256)
    source_language_raw = data.get("source_language", "english")
    source_language = normalize_language(_require_text(source_language_raw, "source_language")) or "english"
    translation_version = str(data.get("version") or "1.0.0").strip() or "1.0.0"
    authors_raw = data.get("authors") or []
    if isinstance(authors_raw, str):
        authors_raw = [authors_raw]
    if not isinstance(authors_raw, list) or not all(isinstance(a, str) for a in authors_raw):
        raise CatalogError("Поле authors должно быть списком строк")
    authors = [a.strip() for a in authors_raw if a.strip()]
    license_text = str(data.get("license") or "").strip()
    updated_at = str(data.get("updated_at") or "").strip()
    description = str(data.get("description") or "").strip()
    schema_raw = data.get("schema_sha256") or []
    if isinstance(schema_raw, str):
        schema_raw = [schema_raw]
    if not isinstance(schema_raw, list) or not all(isinstance(s, str) for s in schema_raw):
        raise CatalogError("Поле schema_sha256 должно быть строкой или списком строк")
    schema_hashes = [s.strip().lower() for s in schema_raw if s.strip()]
    for item in schema_hashes:
        if len(item) != 64 or any(c not in "0123456789abcdef" for c in item):
            raise CatalogError(f"Некорректный SHA-256 в schema_sha256: {item!r}")

    raw_entries = data.get("entries")
    if not isinstance(raw_entries, dict):
        raise CatalogError("Поле entries должно быть объектом {ID: {title, description}}")
    entries: dict[str, dict[str, str]] = {}
    for raw_key, raw_value in raw_entries.items():
        key = _require_text(raw_key, "entries.<key>").strip()
        if not key:
            raise CatalogError("Пустой ключ достижения в entries")
        if not isinstance(raw_value, dict):
            raise CatalogError(f"Запись {key}: ожидается объект с title/description")
        title = raw_value.get("title", "")
        description_value = raw_value.get("description", "")
        if not isinstance(title, str) or not isinstance(description_value, str):
            raise CatalogError(f"Запись {key}: title и description должны быть строками")
        if "\x00" in title or "\x00" in description_value:
            raise CatalogError(f"Запись {key}: недопустимый символ NUL")
        entry: dict[str, str] = {}
        if title.strip():
            check_moderated_text(title, f"{key}.title", max_len=1024)
            entry["title"] = title
        if description_value.strip():
            check_moderated_text(description_value, f"{key}.description", max_len=8192)
            entry["description"] = description_value
        if not entry:
            # Empty translation means "do not change"; omit it from the catalog.
            continue
        entries[key] = entry
    if not entries:
        raise CatalogError("В переводе нет ни одной непустой строки")

    normalized: dict[str, Any] = {
        "format": TRANSLATION_FORMAT,
        "format_version": FORMAT_VERSION,
        "app_id": app_id,
        "game": game,
        "language": language,
        "source_language": source_language,
        "version": translation_version,
        "updated_at": updated_at,
        "authors": authors,
        "license": license_text,
        "schema_sha256": schema_hashes,
        "entries": entries,
    }
    if description:
        normalized["description"] = description
    return normalized


def translation_from_project(
    project: LocalizationProject,
    *,
    version: str = "1.0.0",
    license: str = "",
    authors: Optional[Iterable[str]] = None,
    updated_at: Optional[str] = None,
    game: Optional[str] = None,
    description: str = "",
) -> dict[str, Any]:
    """Build a catalog ``translation.json`` document from an editor project."""
    entries: dict[str, dict[str, str]] = {}
    for item in project.items:
        entry: dict[str, str] = {}
        for field_name, state in item.fields():
            if not state.translatable or not state.translation.strip():
                continue
            entry[field_name] = state.translation
        if entry:
            entries[item.key] = entry
    data = {
        "format": TRANSLATION_FORMAT,
        "format_version": FORMAT_VERSION,
        "app_id": project.app_id,
        "game": game or project.gamename or f"App {project.app_id}",
        "language": normalize_language(project.target_language) or project.target_language,
        "source_language": normalize_language(project.source_language) or "english",
        "version": str(version or "1.0.0"),
        "updated_at": updated_at if updated_at is not None else _now_iso(),
        "authors": [str(a) for a in (authors or []) if str(a).strip()],
        "license": str(license or ""),
        "schema_sha256": [project.schema_sha256] if project.schema_sha256 else [],
        "entries": entries,
    }
    if description:
        data["description"] = description
    return normalize_translation(data)


def translation_entries_for_build(translation: dict[str, Any]) -> dict[str, dict[str, str]]:
    normalized = normalize_translation(translation)
    return {key: dict(value) for key, value in normalized["entries"].items()}


def build_from_translation(
    translation: dict[str, Any],
    original_bytes: bytes,
    *,
    allow_legacy_conversion: bool = False,
) -> BuildResult:
    """Rebuild the user's local schema using a catalog translation."""
    normalized = normalize_translation(translation)
    try:
        schema = SteamSchema(parse_kv_binary(original_bytes))
    except KVParseError as exc:
        return BuildResult(
            ok=False,
            data=None,
            app_id="",
            target_language=normalized["language"],
            source_language=normalized["source_language"],
            changes=[],
            verification=VerificationReport(ok=False, errors=[str(exc)]),
            errors=[f"Исходный файл не является корректной бинарной схемой: {exc}"],
        )
    if schema.app_id and str(schema.app_id) != normalized["app_id"]:
        return BuildResult(
            ok=False,
            data=None,
            app_id=str(schema.app_id),
            target_language=normalized["language"],
            source_language=normalized["source_language"],
            changes=[],
            verification=VerificationReport(ok=False, errors=["App ID не совпадает"]),
            errors=[
                f"App ID перевода ({normalized['app_id']}) не совпадает с App ID схемы ({schema.app_id})"
            ],
        )
    result = apply_translations(
        original_bytes,
        normalized["entries"],
        target_language=normalized["language"],
        source_language=normalized["source_language"],
        allow_legacy_conversion=allow_legacy_conversion,
    )
    if result.unknown_keys:
        result.warnings.append(
            "В схеме нет элементов из перевода (оставлены без изменений): "
            + ", ".join(result.unknown_keys[:10])
            + ("…" if len(result.unknown_keys) > 10 else "")
        )
    if not result.unknown_keys and not result.changes:
        result.warnings.append("В переводе нет строк, применимых к этой схеме")
    return result


def write_translation_file(path: str, translation: dict[str, Any]) -> None:
    normalized = normalize_translation(translation)
    text = json.dumps(normalized, ensure_ascii=False, indent=2) + "\n"
    atomic_write(path, text.encode("utf-8"))


def load_translation_file(path: str) -> dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise CatalogError(f"Не удалось прочитать файл перевода {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"Файл перевода {path} не является корректным JSON: {exc}") from exc
    return normalize_translation(data)


# ======================================================================
# index generation
# ======================================================================
def _relative_url(base: str, path: str) -> str:
    base = (base or "").strip()
    if not base:
        return path
    if not base.endswith("/"):
        base += "/"
    return base + path


def build_catalog_index(
    catalog_root: str,
    *,
    base_url: str = "",
    generated_at: Optional[str] = None,
) -> dict[str, Any]:
    """Scan ``<catalog_root>/games/<appid>/<lang>.json`` and build ``index.json``."""
    root = os.path.abspath(catalog_root)
    games_dir = os.path.join(root, "games")
    if not os.path.isdir(games_dir):
        raise CatalogError(f"Папка каталога не найдена: {games_dir}")
    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    for app_dir in sorted(os.listdir(games_dir)):
        app_path = os.path.join(games_dir, app_dir)
        if not os.path.isdir(app_path):
            continue
        for filename in sorted(os.listdir(app_path)):
            if not filename.lower().endswith(".json"):
                continue
            file_path = os.path.join(app_path, filename)
            if not os.path.isfile(file_path):
                continue
            rel_path = f"games/{app_dir}/{filename}"
            try:
                with open(file_path, "rb") as fh:
                    raw = fh.read()
                data = json.loads(raw.decode("utf-8"))
                normalized = normalize_translation(data)
                if normalized["app_id"] != app_dir:
                    raise CatalogError(
                        f"App ID внутри файла ({normalized['app_id']}) не совпадает с папкой ({app_dir})"
                    )
                if filename.lower() != f"{normalized['language']}.json":
                    raise CatalogError(
                        f"Имя файла {filename} не совпадает с языком перевода ({normalized['language']})"
                    )
            except (OSError, UnicodeDecodeError, json.JSONDecodeError, CatalogError) as exc:
                errors.append(f"{rel_path}: {exc}")
                continue
            fields = sum(len(v) for v in normalized["entries"].values())
            entries.append(
                {
                    "app_id": normalized["app_id"],
                    "game": normalized["game"],
                    "language": normalized["language"],
                    "version": normalized["version"],
                    "updated_at": normalized["updated_at"],
                    "path": rel_path,
                    "sha256": sha256_bytes(raw),
                    "size": len(raw),
                    "achievements": len(normalized["entries"]),
                    "fields": fields,
                    "schema_sha256": normalized["schema_sha256"],
                    "authors": normalized["authors"],
                    "license": normalized["license"],
                }
            )
    if errors and not entries:
        raise CatalogError("Каталог не содержит корректных переводов: " + "; ".join(errors[:5]))
    if errors:
        raise CatalogError("Ошибки валидации каталога: " + "; ".join(errors[:10]))
    entries.sort(key=lambda e: (e["app_id"], e["language"], e["path"]))
    base = (base_url or "").strip()
    if base and not base.endswith("/"):
        base += "/"
    if generated_at is None:
        stamps = [e["updated_at"] for e in entries if e.get("updated_at")]
        generated_at = max(stamps) if stamps else _now_iso()
    return {
        "format": CATALOG_FORMAT,
        "format_version": FORMAT_VERSION,
        "generated_at": generated_at,
        "base_url": base,
        "entries": entries,
    }


def write_catalog_index(
    catalog_root: str,
    *,
    output_path: Optional[str] = None,
    base_url: str = "",
    generated_at: Optional[str] = None,
) -> dict[str, Any]:
    index = build_catalog_index(catalog_root, base_url=base_url, generated_at=generated_at)
    path = output_path or os.path.join(os.path.abspath(catalog_root), "index.json")
    text = json.dumps(index, ensure_ascii=False, indent=2) + "\n"
    atomic_write(path, text.encode("utf-8"))
    return index


def _validate_index(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CatalogError("index.json должен быть JSON-объектом")
    if data.get("format") != CATALOG_FORMAT:
        raise CatalogError(f"Неизвестный формат каталога: {data.get('format')!r}")
    if data.get("format_version") != FORMAT_VERSION:
        raise CatalogError(f"Неподдерживаемая версия каталога: {data.get('format_version')!r}")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise CatalogError("index.json: поле entries должно быть списком")
    for entry in entries:
        if not isinstance(entry, dict):
            raise CatalogError("index.json: запись каталога должна быть объектом")
        _normalize_app_id(entry.get("app_id"))
        _require_text(entry.get("language"), "index.entries.language")
        _require_text(entry.get("path"), "index.entries.path")
        sha = _require_text(entry.get("sha256"), "index.entries.sha256")
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha.lower()):
            raise CatalogError(f"index.json: некорректный SHA-256 у {entry.get('path')}")
    return data


# ======================================================================
# client with local cache
# ======================================================================
class CatalogClient:
    """Download and cache the catalog and its translation files."""

    def __init__(
        self,
        index_url: Optional[str] = None,
        *,
        cache_dir: Optional[str] = None,
        fetcher: Optional[Callable[[str], bytes]] = None,
        timeout: float = 15.0,
        require_signature: Optional[bool] = None,
        public_key_hex: str = CATALOG_PUBLIC_KEY_HEX,
    ) -> None:
        self.index_url = index_url or default_catalog_url()
        self.cache_dir = os.path.abspath(cache_dir or default_catalog_cache_dir())
        self._fetcher = fetcher
        self.timeout = timeout
        self.last_error = ""
        self.public_key_hex = public_key_hex
        # Official GitHub Pages catalog is always signed; local/custom mirrors
        # may omit the signature for development/tests, but a present signature is verified.
        self.require_signature = (
            self.index_url.startswith(OFFICIAL_CATALOG_PREFIX) if require_signature is None else bool(require_signature)
        )

    # -- cache helpers -------------------------------------------------
    def _cache_path(self, *parts: str) -> str:
        return os.path.join(self.cache_dir, *parts)

    def _read_cache(self, path: str) -> Optional[bytes]:
        try:
            with open(path, "rb") as fh:
                return fh.read()
        except OSError:
            return None

    def _write_cache(self, path: str, data: bytes) -> None:
        try:
            atomic_write(path, data)
        except OSError:
            pass

    def _fetch(self, url: str) -> bytes:
        if self._fetcher is not None:
            return self._fetcher(url)
        request = urllib.request.Request(url, headers={"User-Agent": "AchLocalizer/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.read()
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise CatalogError(f"Не удалось загрузить {url}: {exc}") from exc

    # -- public API ----------------------------------------------------
    def _load_index_bytes(self, raw: bytes, signature: Optional[bytes]) -> dict[str, Any]:
        data = _validate_index(json.loads(raw.decode("utf-8")))
        if signature is not None:
            if not verify_index_signature(raw, signature.decode("ascii", "ignore"), self.public_key_hex):
                raise CatalogError("Подпись каталога недействительна (index.json.sig)")
        elif self.require_signature:
            raise CatalogError("Каталог не подписан: отсутствует index.json.sig")
        return data

    def _fetch_index_pair(self, *, refresh: bool = False) -> tuple[bytes, Optional[bytes]]:
        raw = self._fetch(self.index_url)
        if not self.require_signature:
            return raw, None
        try:
            sig = self._fetch(self.index_url + ".sig")
        except Exception as exc:  # noqa: BLE001
            raise CatalogError("Каталог не подписан: не удалось загрузить index.json.sig") from exc
        return raw, sig

    def index(self, *, refresh: bool = False) -> dict[str, Any]:
        cache_path = self._cache_path("index.json")
        sig_cache_path = self._cache_path("index.sig")
        if not refresh:
            cached = self._read_cache(cache_path)
            cached_sig = self._read_cache(sig_cache_path)
            if cached is not None:
                try:
                    if self.require_signature:
                        return self._load_index_bytes(cached, cached_sig)
                    return _validate_index(json.loads(cached.decode("utf-8")))
                except (UnicodeDecodeError, json.JSONDecodeError, CatalogError):
                    pass
        try:
            raw, sig = self._fetch_index_pair(refresh=refresh)
            data = self._load_index_bytes(raw, sig)
        except (UnicodeDecodeError, json.JSONDecodeError, CatalogError) as exc:
            self.last_error = str(exc)
            cached = self._read_cache(cache_path)
            cached_sig = self._read_cache(sig_cache_path)
            if cached is not None:
                try:
                    if self.require_signature:
                        return self._load_index_bytes(cached, cached_sig)
                    return _validate_index(json.loads(cached.decode("utf-8")))
                except (UnicodeDecodeError, json.JSONDecodeError, CatalogError):
                    pass
            raise CatalogError(f"Каталог недоступен: {exc}") from exc
        self._write_cache(cache_path, raw)
        if sig is not None:
            self._write_cache(sig_cache_path, sig)
        return data

    def find(self, app_id: str, language: Optional[str] = None) -> list[dict[str, Any]]:
        wanted_id = _normalize_app_id(app_id)
        wanted_lang = normalize_language(language) if language else None
        index = self.index()
        result = []
        for entry in index.get("entries", []):
            if str(entry.get("app_id")) != wanted_id:
                continue
            if wanted_lang and normalize_language(entry.get("language")) != wanted_lang:
                continue
            result.append(entry)
        return result

    def _resolve_entry_url(self, index: dict[str, Any], entry: dict[str, Any]) -> str:
        path = str(entry.get("path") or "")
        if path.startswith("http://") or path.startswith("https://"):
            return path
        base = str(index.get("base_url") or "").strip()
        if not base:
            base = self.index_url
            if "/" in base:
                base = base.rsplit("/", 1)[0]
            else:
                base = ""
        return _relative_url(base, path)

    def translation_url(self, entry: dict[str, Any], *, refresh: bool = False) -> str:
        index = self.index(refresh=refresh)
        return self._resolve_entry_url(index, entry)

    def get_translation(self, entry: dict[str, Any], *, refresh: bool = False) -> dict[str, Any]:
        sha = str(entry.get("sha256") or "").strip().lower()
        if not sha:
            raise CatalogError("В записи каталога нет SHA-256 перевода")
        blob_path = self._cache_path("blobs", f"{sha}.json")
        cached = self._read_cache(blob_path)
        if cached is not None and not refresh:
            if sha256_bytes(cached) == sha:
                try:
                    return normalize_translation(
                        json.loads(cached.decode("utf-8")),
                        expected_app_id=str(entry.get("app_id") or "") or None,
                        expected_language=str(entry.get("language") or "") or None,
                    )
                except (UnicodeDecodeError, json.JSONDecodeError, CatalogError):
                    pass
        url = self._resolve_entry_url(self.index(), entry)
        try:
            raw = self._fetch(url)
        except CatalogError:
            if cached is not None and sha256_bytes(cached) == sha:
                try:
                    return normalize_translation(
                        json.loads(cached.decode("utf-8")),
                        expected_app_id=str(entry.get("app_id") or "") or None,
                        expected_language=str(entry.get("language") or "") or None,
                    )
                except (UnicodeDecodeError, json.JSONDecodeError, CatalogError):
                    pass
            raise
        actual = sha256_bytes(raw)
        if actual != sha:
            raise CatalogError(
                f"SHA-256 перевода не совпадает с каталогом: ожидалось {sha}, получено {actual}"
            )
        try:
            data = json.loads(raw.decode("utf-8"))
            normalized = normalize_translation(
                data,
                expected_app_id=str(entry.get("app_id") or "") or None,
                expected_language=str(entry.get("language") or "") or None,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, CatalogError) as exc:
            raise CatalogError(f"Получен некорректный файл перевода: {exc}") from exc
        self._write_cache(blob_path, raw)
        return normalized
