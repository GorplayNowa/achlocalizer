"""Game artwork and achievement icons.

Three sources, in order of preference for every asset:

1. **Local Steam cache** — ``Steam\\appcache\\librarycache\\<App ID>\\``:
   game icon (32x32 hash-named ``*.jpg``), ``logo.png``, cover
   ``library_600x900.jpg``, ``header.jpg`` / ``library_header.jpg`` (sometimes
   in a hash-named subfolder), ``library_hero.jpg`` (root or subfolder) and
   ``library_hero_blur.jpg``.  No network, no keys.
2. **Local artwork cache** — ``%LOCALAPPDATA%\\AchLocalizer\\artwork\\<App ID>\\``:
   files downloaded earlier (``hero.*``, ``logo.*``, ``icon.*``, ``cover.*``),
   plus user-supplied achievement icons in ``achievements\\<API_NAME>.<ext>`` or
   ``achievements\\<icon file name from schema>``.
3. **Optional network providers** (only when the user supplies a key in the
   settings or via environment variables):
   * Steam Web API ``ISteamUserStats/GetSchemaForGame/v2`` (key: ``STEAM_API_KEY``)
     — official icon / gray icon URLs for every achievement; images are cached
     individually in ``artwork\\<App ID>\\achievements\\``.
   * SteamGridDB API v2 (token: ``STEAMGRIDDB_API_KEY``) — hero, logo, icon and
     cover for games missing from the local Steam library cache; cached in
     ``artwork\\<App ID>\\``.  Assets provided by SteamGridDB.

This module is framework-agnostic (stdlib only) so it can be unit-tested and
called from worker threads; the GUI layer (``ui/app.py``) calls it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

__all__ = [
    "ArtworkError",
    "GameArtwork",
    "default_artwork_root",
    "app_art_dir",
    "find_local_game_art",
    "cached_game_art",
    "load_game_art",
    "achievement_icon_for",
    "download_achievement_icon",
    "is_hash_icon_file",
    "direct_cdn_icon_url",
    "download_direct_cdn_icon",
    "load_achievement_icon_map",
    "fetch_steam_schema_icons",
    "fetch_steamgriddb_art",
    "clear_artwork_cache",
    "STEAM_API_KEY_ENV",
    "STEAMGRIDDB_API_KEY_ENV",
    "STEAM_CDN_ICON_BASE",
]

STEAM_API_KEY_ENV = "STEAM_API_KEY"
STEAMGRIDDB_API_KEY_ENV = "STEAMGRIDDB_API_KEY"

USER_AGENT = "AchLocalizer/1.0 (+https://AchLocalizer)"
#: Public Steam CDN used for achievement icons when the schema stores the hash file name.
STEAM_CDN_ICON_BASE = "https://cdn.cloudflare.steamstatic.com/steamcommunity/public/images/apps"
_HASH_ICON_RE = re.compile(r"^[0-9a-fA-F]{40}\.(?:jpg|jpeg|png)$")
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".ico", ".bmp")
_KNOWN_LIBRARYCACHE_NAMES = frozenset(
    {
        "logo.png",
        "logo_2x.png",
        "logo.jpg",
        "logo.webp",
        "logo_2x.jpg",
        "header.jpg",
        "header.png",
        "header_2x.jpg",
        "library_header.jpg",
        "library_header_2x.jpg",
        "library_600x900.jpg",
        "library_600x900_2x.jpg",
        "library_600x900.png",
        "library_600x900_2x.png",
        "library_hero.jpg",
        "library_hero_2x.jpg",
        "library_hero.png",
        "library_hero_2x.png",
        "library_hero_blur.jpg",
        "library_hero_blur_2x.jpg",
        "library_hero_blur.png",
        "hero.jpg",
        "hero.png",
        "cover.jpg",
        "cover.png",
        "icon.jpg",
        "icon.png",
        "library_icon.jpg",
        "library_icon.png",
    }
)


class ArtworkError(RuntimeError):
    """Raised when an artwork provider cannot be reached or rejects the key."""


@dataclass
class GameArtwork:
    app_id: str
    icon: Optional[str] = None
    logo: Optional[str] = None
    hero: Optional[str] = None
    cover: Optional[str] = None
    header: Optional[str] = None
    hero_blur: Optional[str] = None
    source: str = ""
    notes: list[str] = field(default_factory=list)

    def best_background(self) -> Optional[str]:
        """Wide picture for the game header card."""
        for candidate in (self.hero, self.cover, self.header, self.hero_blur):
            if candidate and os.path.isfile(candidate):
                return candidate
        return None

    def missing_wide_assets(self) -> list[str]:
        missing: list[str] = []
        if not (self.hero and os.path.isfile(self.hero)):
            missing.append("hero")
        if not (self.logo and os.path.isfile(self.logo)):
            missing.append("logo")
        if not (self.icon and os.path.isfile(self.icon)):
            missing.append("icon")
        if not (self.cover and os.path.isfile(self.cover)):
            missing.append("cover")
        return missing

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "icon": self.icon,
            "logo": self.logo,
            "hero": self.hero,
            "cover": self.cover,
            "header": self.header,
            "hero_blur": self.hero_blur,
            "source": self.source,
            "notes": list(self.notes),
        }


# ----------------------------------------------------------------------
# paths and local files
# ----------------------------------------------------------------------
def default_artwork_root() -> str:
    env = os.environ.get("ACHLOC_ARTWORK_DIR")
    if env:
        return os.path.abspath(os.path.expanduser(env))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AchLocalizer", "artwork")
    return os.path.join(os.path.expanduser("~"), ".local", "share", "achlocalizer", "artwork")


def app_art_dir(artwork_root: str, app_id: str) -> str:
    return os.path.join(os.path.abspath(artwork_root), str(app_id))


def _first_existing(directory: str, names: dict[str, str], candidates: tuple[str, ...]) -> Optional[str]:
    for candidate in candidates:
        actual = names.get(candidate.lower())
        if actual:
            full = os.path.join(directory, actual)
            if os.path.isfile(full):
                return full
    return None


def find_local_game_art(app_id: str, librarycache_dir: Optional[str]) -> GameArtwork:
    """Collect game artwork cached by the Steam client (no network)."""
    art = GameArtwork(app_id=str(app_id), source="")
    if not librarycache_dir:
        return art
    directory = os.path.join(librarycache_dir, str(app_id))
    if not os.path.isdir(directory):
        return art
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return art
    files = [n for n in names if os.path.isfile(os.path.join(directory, n))]
    file_map = {n.lower(): n for n in files}
    subdirs = [n for n in names if os.path.isdir(os.path.join(directory, n))]

    found_any = False
    art.logo = _first_existing(directory, file_map, ("logo.png", "logo_2x.png", "logo.webp", "logo.jpg"))
    art.cover = _first_existing(
        directory,
        file_map,
        ("library_600x900.jpg", "library_600x900_2x.jpg", "library_600x900.png", "library_600x900_2x.png", "cover.jpg", "cover.png"),
    )
    art.hero = _first_existing(directory, file_map, ("library_hero.jpg", "library_hero_2x.jpg", "library_hero.png", "hero.jpg", "hero.png"))
    art.header = _first_existing(directory, file_map, ("header.jpg", "header.png", "library_header.jpg", "library_header_2x.jpg"))
    art.hero_blur = _first_existing(directory, file_map, ("library_hero_blur.jpg", "library_hero_blur_2x.jpg", "library_hero_blur.png"))

    # The 32x32 game icon in librarycache is a hash-named jpg without a fixed name.
    for name in files:
        low = name.lower()
        if low in _KNOWN_LIBRARYCACHE_NAMES:
            continue
        if low.endswith(_IMAGE_EXTS):
            art.icon = os.path.join(directory, name)
            break

    # Some Steam versions keep header/hero in hash-named subfolders.
    if not (art.hero and art.header and art.cover):
        for sub in sorted(subdirs):
            sub_dir = os.path.join(directory, sub)
            try:
                sub_names = sorted(os.listdir(sub_dir))
            except OSError:
                continue
            sub_files = [n for n in sub_names if os.path.isfile(os.path.join(sub_dir, n))]
            sub_map = {n.lower(): n for n in sub_files}
            if not art.hero:
                art.hero = _first_existing(sub_dir, sub_map, ("library_hero.jpg", "library_hero_2x.jpg", "library_hero.png", "hero.jpg"))
            if not art.header:
                art.header = _first_existing(sub_dir, sub_map, ("library_header.jpg", "library_header_2x.jpg", "header.jpg"))
            if not art.cover:
                art.cover = _first_existing(sub_dir, sub_map, ("library_600x900.jpg", "library_600x900.png"))
            if not art.hero_blur:
                art.hero_blur = _first_existing(sub_dir, sub_map, ("library_hero_blur.jpg",))

    found_any = any((art.icon, art.logo, art.hero, art.cover, art.header, art.hero_blur))
    if found_any:
        art.source = "librarycache"
    return art


def cached_game_art(app_id: str, artwork_root: str) -> GameArtwork:
    """Artwork previously downloaded into the local cache (e.g. SteamGridDB)."""
    art = GameArtwork(app_id=str(app_id), source="")
    directory = app_art_dir(artwork_root, app_id)
    if not os.path.isdir(directory):
        return art
    try:
        names = sorted(n for n in os.listdir(directory) if os.path.isfile(os.path.join(directory, n)))
    except OSError:
        return art
    lower = {n.lower(): n for n in names}

    def pick(prefix: str) -> Optional[str]:
        for ext in _IMAGE_EXTS:
            actual = lower.get(prefix + ext)
            if actual:
                return os.path.join(directory, actual)
        return None

    art.icon = pick("icon")
    art.logo = pick("logo")
    art.hero = pick("hero")
    art.cover = pick("cover")
    art.header = pick("header")
    art.hero_blur = pick("hero_blur")
    if any((art.icon, art.logo, art.hero, art.cover, art.header, art.hero_blur)):
        art.source = "cache"
    return art


def load_game_art(app_id: str, librarycache_dir: Optional[str], artwork_root: str) -> GameArtwork:
    """Merge official local Steam art with the local download cache.

    Local Steam cache wins for assets it has; the artwork cache fills gaps.
    """
    local = find_local_game_art(app_id, librarycache_dir)
    cached = cached_game_art(app_id, artwork_root)
    sources: list[str] = []
    if local.source:
        sources.append(local.source)
    if cached.source:
        sources.append(cached.source)
    merged = GameArtwork(app_id=str(app_id), source="+".join(sources))
    for attr in ("icon", "logo", "hero", "cover", "header", "hero_blur"):
        value = getattr(local, attr) or getattr(cached, attr)
        setattr(merged, attr, value)
    return merged


# ----------------------------------------------------------------------
# achievement icons
# ----------------------------------------------------------------------
def _achievements_dir(artwork_root: str, app_id: str) -> str:
    return os.path.join(app_art_dir(artwork_root, app_id), "achievements")


def _icon_map_path(artwork_root: str, app_id: str) -> str:
    return os.path.join(app_art_dir(artwork_root, app_id), "achievement_icons.json")


def load_achievement_icon_map(app_id: str, artwork_root: str) -> dict[str, dict[str, str]]:
    """Return ``{api_name: {"icon": url, "icongray": url}}`` saved by the Steam API fetch."""
    path = _icon_map_path(artwork_root, app_id)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        achievements = data.get("achievements", {}) if isinstance(data, dict) else {}
        if isinstance(achievements, dict):
            return {
                str(name): {str(k): str(v) for k, v in entry.items() if isinstance(v, str)}
                for name, entry in achievements.items()
                if isinstance(entry, dict)
            }
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    return {}


def _safe_url_basename(url: str) -> str:
    path = urllib.parse.urlparse(url).path
    name = os.path.basename(urllib.parse.unquote(path))
    name = "".join(ch for ch in name if ch.isalnum() or ch in "._-")
    if not name:
        name = "icon.jpg"
    if not os.path.splitext(name)[1]:
        name += ".jpg"
    return name


def achievement_icon_for(
    app_id: str,
    artwork_root: str,
    api_name: str,
    icon_file: str = "",
    *,
    gray: bool = False,
    meta: Optional[dict[str, dict[str, str]]] = None,
) -> Optional[str]:
    """Return a local file path for an achievement icon, or None.

    Lookup order: user-provided ``<API_NAME>.<ext>`` in ``achievements/``,
    user-provided file named like the schema ``icon``/``icon_gray`` value,
    then a previously downloaded icon referenced by the icon URL map.
    """
    directory = _achievements_dir(artwork_root, app_id)
    if not os.path.isdir(directory):
        return None
    api_name = (api_name or "").strip()
    candidates: list[str] = []
    if api_name:
        for ext in _IMAGE_EXTS:
            candidates.append(api_name + ext)
    if icon_file:
        base = os.path.basename(icon_file.replace("\\", "/"))
        candidates.append(base)
        if not os.path.splitext(base)[1]:
            for ext in _IMAGE_EXTS:
                candidates.append(base + ext)
    for name in candidates:
        path = os.path.join(directory, name)
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    if meta is None:
        meta = load_achievement_icon_map(app_id, artwork_root)
    entry = meta.get(api_name) if isinstance(meta, dict) else None
    if isinstance(entry, dict):
        if gray:
            urls = [entry.get("icongray", ""), entry.get("icon", "")]
        else:
            urls = [entry.get("icon", ""), entry.get("icongray", "")]
        for url in urls:
            if not url:
                continue
            path = os.path.join(directory, _safe_url_basename(url))
            if os.path.isfile(path) and os.path.getsize(path) > 0:
                return path
    return None


def download_achievement_icon(
    app_id: str,
    artwork_root: str,
    url: str,
    *,
    filename: Optional[str] = None,
    timeout: float = 15.0,
    http_download: Optional[Callable[..., bytes]] = None,
) -> str:
    """Download one achievement icon into the artwork cache and return its path."""
    directory = _achievements_dir(artwork_root, app_id)
    os.makedirs(directory, exist_ok=True)
    name = filename or _safe_url_basename(url)
    path = os.path.join(directory, name)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        return path
    downloader = http_download or _http_download
    data = downloader(url, timeout=timeout)
    if not data:
        raise ArtworkError("Сервер вернул пустой файл иконки")
    _atomic_write(path, data)
    return path


def is_hash_icon_file(name: Optional[str]) -> bool:
    """True for modern schema icon names like ``db8a15d2…e970.jpg`` (SHA-1 hash)."""
    return bool(name and _HASH_ICON_RE.match(os.path.basename(str(name).replace("\\", "/"))))


def direct_cdn_icon_url(app_id: str, icon_file: Optional[str]) -> Optional[str]:
    """Keyless Steam CDN URL for modern schemas whose ``icon`` is a hash file name.

    Older schemas (e.g. Portal 2) store semantic names such as
    ``SURVIVE_CONTAINER_RIDE.jpg`` which are not CDN file names; for those this
    returns None and the Steam Web API key (or local icons) is required.
    """
    if not is_hash_icon_file(icon_file):
        return None
    app_id = str(app_id or "").strip()
    if not app_id.isdigit():
        return None
    name = os.path.basename(str(icon_file).replace("\\", "/"))
    return f"{STEAM_CDN_ICON_BASE}/{app_id}/{name}"


def download_direct_cdn_icon(
    app_id: str,
    artwork_root: str,
    icon_file: Optional[str],
    *,
    timeout: float = 12.0,
    http_download: Optional[Callable[..., bytes]] = None,
) -> Optional[str]:
    """Download one hash-named achievement icon from the Steam CDN into the cache.

    Returns the local file path, or None when ``icon_file`` is not a CDN hash
    name.  Already cached files are returned without a network request.
    """
    url = direct_cdn_icon_url(app_id, icon_file)
    if url is None:
        return None
    name = os.path.basename(str(icon_file).replace("\\", "/"))
    directory = _achievements_dir(artwork_root, app_id)
    path = os.path.join(directory, name)
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        return path
    downloader = http_download or _http_download
    data = downloader(url, timeout=timeout)
    if not data:
        raise ArtworkError("Сервер вернул пустой файл иконки")
    os.makedirs(directory, exist_ok=True)
    _atomic_write(path, data)
    return path


# ----------------------------------------------------------------------
# network helpers
# ----------------------------------------------------------------------
def _http_json(url: str, headers: Optional[dict[str, str]] = None, timeout: float = 10.0) -> Any:
    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https APIs
        raw = response.read()
    return json.loads(raw.decode("utf-8", errors="replace"))


def _http_download(url: str, headers: Optional[dict[str, str]] = None, timeout: float = 20.0) -> bytes:
    request_headers = {"User-Agent": USER_AGENT}
    if headers:
        request_headers.update(headers)
    request = urllib.request.Request(url, headers=request_headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - fixed https APIs
        return response.read()


def _atomic_write(path: str, data: bytes) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _http_error_text(exc: urllib.error.HTTPError, service: str) -> str:
    if exc.code in (401, 403):
        return f"{service}: ключ отклонён или нет доступа (HTTP {exc.code})"
    if exc.code == 404:
        return f"{service}: данные не найдены (HTTP 404)"
    if exc.code == 429:
        return f"{service}: превышен лимит запросов (HTTP 429)"
    return f"{service}: HTTP {exc.code}"


# ----------------------------------------------------------------------
# Steam Web API: official achievement icon URLs
# ----------------------------------------------------------------------
def fetch_steam_schema_icons(
    app_id: str,
    api_key: str,
    artwork_root: str,
    *,
    language: str = "english",
    timeout: float = 12.0,
    http_json: Optional[Callable[..., Any]] = None,
    http_download: Optional[Callable[..., bytes]] = None,
    download_icons: bool = False,
    max_download: int = 240,
) -> dict[str, dict[str, str]]:
    """Fetch achievement icon URLs from ``ISteamUserStats/GetSchemaForGame/v2``.

    Saves the mapping to ``artwork/<app_id>/achievement_icons.json`` and
    returns ``{api_name: {"icon": url, "icongray": url}}``.  With
    ``download_icons=True`` the first ``max_download`` icons are saved into
    ``artwork/<app_id>/achievements/`` as well.
    """
    api_key = (api_key or "").strip()
    if not api_key:
        raise ArtworkError("Не задан ключ Steam Web API")
    params = urllib.parse.urlencode({"key": api_key, "appid": str(app_id), "l": language or "english"})
    url = f"https://api.steampowered.com/ISteamUserStats/GetSchemaForGame/v2/?{params}"
    getter = http_json or _http_json
    try:
        data = getter(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        raise ArtworkError(_http_error_text(exc, "Steam Web API")) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ArtworkError(f"Steam Web API недоступен: {exc}") from exc
    except ValueError as exc:
        raise ArtworkError(f"Steam Web API вернул некорректный JSON: {exc}") from exc

    raw_achievements: list[Any] = []
    if isinstance(data, dict):
        game = data.get("game")
        if isinstance(game, dict):
            stats = game.get("availableGameStats")
            if isinstance(stats, dict) and isinstance(stats.get("achievements"), list):
                raw_achievements = stats["achievements"]
        if not raw_achievements:
            playerstats = data.get("playerstats")
            if isinstance(playerstats, dict) and isinstance(playerstats.get("achievements"), list):
                raw_achievements = playerstats["achievements"]
    if not raw_achievements:
        raise ArtworkError(
            "Steam Web API не вернул достижения для этого App ID (проверьте ключ и App ID)"
        )

    mapping: dict[str, dict[str, str]] = {}
    for entry in raw_achievements:
        if not isinstance(entry, dict):
            continue
        api_name = str(entry.get("name") or entry.get("apiname") or "").strip()
        if not api_name:
            continue
        icons: dict[str, str] = {}
        if isinstance(entry.get("icon"), str):
            icons["icon"] = entry["icon"]
        if isinstance(entry.get("icongray"), str):
            icons["icongray"] = entry["icongray"]
        if icons:
            mapping[api_name] = icons

    directory = app_art_dir(artwork_root, app_id)
    os.makedirs(directory, exist_ok=True)
    payload = {
        "app_id": str(app_id),
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "achievements": mapping,
    }
    _atomic_write(_icon_map_path(artwork_root, app_id), json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))

    if download_icons:
        downloader = http_download or _http_download
        done = 0
        for api_name, icons in mapping.items():
            if done >= max_download:
                break
            icon_url = icons.get("icon") or icons.get("icongray")
            gray_url = icons.get("icongray")
            try:
                if icon_url:
                    download_achievement_icon(app_id, artwork_root, icon_url, timeout=timeout, http_download=downloader)
                    done += 1
                if gray_url and gray_url != icon_url:
                    download_achievement_icon(app_id, artwork_root, gray_url, timeout=timeout, http_download=downloader)
            except (ArtworkError, OSError, urllib.error.URLError, TimeoutError):
                continue
    return mapping


# ----------------------------------------------------------------------
# SteamGridDB API v2: hero / logo / icon / cover fallback
# ----------------------------------------------------------------------
_SGDB_BASE = "https://www.steamgriddb.com/api/v2"


def _sgdb_ext(asset: dict[str, Any], url: str) -> str:
    path_ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    if path_ext in _IMAGE_EXTS:
        return path_ext
    mime = str(asset.get("mime") or "").lower()
    if "png" in mime:
        return ".png"
    if "webp" in mime:
        return ".webp"
    return ".jpg"


def _sgdb_pick(items: Any, wide: bool = False) -> Optional[dict[str, Any]]:
    if not isinstance(items, list):
        return None
    candidates = [it for it in items if isinstance(it, dict) and isinstance(it.get("url"), str) and it["url"]]
    if not candidates:
        return None
    # Prefer static assets (Qt shows static images reliably); then official style.
    candidates.sort(
        key=lambda it: (
            0 if str(it.get("type", "static")).lower() != "animated" else 1,
            0 if str(it.get("style", "")).lower() == "official" else 1,
        )
    )
    return candidates[0]


def fetch_steamgriddb_art(
    app_id: str,
    api_key: str,
    artwork_root: str,
    *,
    timeout: float = 12.0,
    http_json: Optional[Callable[..., Any]] = None,
    http_download: Optional[Callable[..., bytes]] = None,
) -> dict[str, Any]:
    """Download hero, logo, icon and cover (600x900 grid) for an App ID.

    Requires a personal SteamGridDB API token (free).  Assets are cached in
    ``artwork/<app_id>/`` and reused afterwards; callers should apply the
    attribution notice "Assets provided by SteamGridDB".
    """
    api_key = (api_key or "").strip()
    if not api_key:
        raise ArtworkError("Не задан токен SteamGridDB")
    headers = {"Authorization": f"Bearer {api_key}"}
    getter = http_json or _http_json
    downloader = http_download or _http_download
    directory = app_art_dir(artwork_root, app_id)
    os.makedirs(directory, exist_ok=True)

    plans = (
        ("hero", f"{_SGDB_BASE}/heroes/steam/{app_id}", True),
        ("logo", f"{_SGDB_BASE}/logos/steam/{app_id}", False),
        ("icon", f"{_SGDB_BASE}/icons/steam/{app_id}", False),
        ("cover", f"{_SGDB_BASE}/grids/steam/{app_id}?dimensions=600x900", False),
    )
    downloaded: dict[str, str] = {}
    errors: list[str] = []
    for kind, url, wide in plans:
        try:
            data = getter(url, headers=headers, timeout=timeout)
        except urllib.error.HTTPError as exc:
            errors.append(_http_error_text(exc, f"SteamGridDB ({kind})"))
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            errors.append(f"SteamGridDB ({kind}) недоступен: {exc}")
            continue
        except ValueError as exc:
            errors.append(f"SteamGridDB ({kind}): некорректный JSON: {exc}")
            continue
        if isinstance(data, dict) and data.get("success") is False:
            errors.append(f"SteamGridDB ({kind}): {data.get('errors') or 'ошибка API'}")
            continue
        items = data.get("data") if isinstance(data, dict) else None
        asset = _sgdb_pick(items, wide=wide)
        if asset is None:
            continue
        asset_url = asset["url"]
        ext = _sgdb_ext(asset, asset_url)
        # Remove older cached files of the same kind with another extension.
        for old_ext in _IMAGE_EXTS:
            old_path = os.path.join(directory, kind + old_ext)
            if old_ext != ext and os.path.isfile(old_path):
                try:
                    os.unlink(old_path)
                except OSError:
                    pass
        try:
            blob = downloader(asset_url, timeout=timeout)
            if not blob:
                errors.append(f"SteamGridDB ({kind}): пустой файл")
                continue
            target = os.path.join(directory, kind + ext)
            _atomic_write(target, blob)
            downloaded[kind] = target
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ArtworkError) as exc:
            errors.append(f"SteamGridDB ({kind}): не удалось скачать файл: {exc}")
    if not downloaded and errors:
        raise ArtworkError("; ".join(errors[:3]))
    return {"app_id": str(app_id), "downloaded": downloaded, "errors": errors, "provider": "steamgriddb"}


def clear_artwork_cache(artwork_root: str, app_id: Optional[str] = None) -> int:
    """Delete cached artwork (for one App ID or all).  Returns removed file count."""
    root = os.path.abspath(artwork_root)
    targets: list[str] = []
    if app_id:
        targets.append(os.path.join(root, str(app_id)))
    elif os.path.isdir(root):
        targets.extend(os.path.join(root, name) for name in os.listdir(root) if os.path.isdir(os.path.join(root, name)))
    removed = 0
    for target in targets:
        if os.path.isdir(target):
            for _dirpath, _dirnames, filenames in os.walk(target):
                removed += len(filenames)
            shutil.rmtree(target, ignore_errors=True)
    return removed
