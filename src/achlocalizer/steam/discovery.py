"""Steam installation, library and achievement-schema discovery.

Sources of truth (all read-only):

* Windows registry (``HKCU\\Software\\Valve\\Steam`` → ``SteamPath``) and the
  standard installation folders;
* ``<Steam>\\steamapps\\libraryfolders.vdf`` for library folders;
* ``<library>\\steamapps\\appmanifest_<app_id>.acf`` for game names;
* ``<Steam>\\appcache\\stats\\UserGameStatsSchema_<app_id>.bin`` for schemas.

Nothing in this module modifies any file.
"""

from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

__all__ = [
    "SteamNotFoundError",
    "SteamGame",
    "SteamDiscovery",
    "parse_vdf",
    "find_steam_roots",
    "get_libraries",
    "quick_gamename",
    "scan_schema_file",
    "parse_appmanifest",
    "resolve_schema_path",
    "SCHEMA_FILE_RE",
]

SCHEMA_FILE_RE = re.compile(r"^UserGameStatsSchema_(\d+)\.bin$", re.IGNORECASE)
_APP_ID_RE = re.compile(r"^\d+$")
_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


class SteamNotFoundError(RuntimeError):
    """Raised when no Steam installation can be located."""


# ======================================================================
# Valve text VDF (libraryfolders.vdf, appmanifest_*.acf)
# ======================================================================
def _tokenize_vdf(text: str) -> list[str]:
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n\ufeff":
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if ch in "{}":
            tokens.append(ch)
            i += 1
            continue
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n and text[i] != '"':
                c = text[i]
                if c == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    buf.append(_ESCAPES.get(nxt, "\\" + nxt))
                    i += 2
                else:
                    buf.append(c)
                    i += 1
            i += 1  # closing quote
            tokens.append("".join(buf))
            continue
        # Unquoted token (including bracketed platform conditions [0]!0)
        j = i
        while j < n and text[j] not in " \t\r\n{}":
            j += 1
        tokens.append(text[i:j])
        i = j
    return tokens


def parse_vdf(text: str) -> dict[str, Any]:
    """Parse Valve's text KeyValues (VDF) into nested Python dicts."""
    tokens = _tokenize_vdf(text)
    pos = 0
    n = len(tokens)

    def parse_block() -> dict[str, Any]:
        nonlocal pos
        result: dict[str, Any] = {}
        while pos < n:
            tok = tokens[pos]
            if tok == "}":
                pos += 1
                return result
            key = tok
            pos += 1
            if pos >= n:
                raise ValueError("Неожиданный конец VDF: нет значения для ключа " + repr(key))
            if tokens[pos] == "{":
                pos += 1
                value: Any = parse_block()
            elif tokens[pos] == "}":
                # malformed; treat as empty value and let caller consume brace
                value = ""
            else:
                value = tokens[pos]
                pos += 1
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key].update(value)
            else:
                result[key] = value
        return result

    root: dict[str, Any] = {}
    while pos < n:
        tok = tokens[pos]
        if tok == "}":
            pos += 1
            continue
        key = tok
        pos += 1
        if pos >= n:
            root[key] = ""
            break
        if tokens[pos] == "{":
            pos += 1
            root[key] = parse_block()
        else:
            root[key] = tokens[pos]
            pos += 1
    return root


def _vdf_get(mapping: Any, key: str, default: Any = None) -> Any:
    if not isinstance(mapping, dict):
        return default
    if key in mapping:
        return mapping[key]
    low = key.lower()
    for k, v in mapping.items():
        if str(k).lower() == low:
            return v
    return default


# ======================================================================
# Steam roots and libraries
# ======================================================================
def _registry_steam_paths() -> list[str]:
    paths: list[str] = []
    if os.name != "nt":
        return paths
    try:
        import winreg  # type: ignore
    except ImportError:
        return paths

    def read_value(hive: Any, subkey: str, value_name: str) -> Optional[str]:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _kind = winreg.QueryValueEx(key, value_name)
                return str(value) if value else None
        except OSError:
            return None

    steam_path = read_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath")
    if steam_path:
        paths.append(steam_path)
    steam_exe = read_value(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamExe")
    if steam_exe:
        paths.append(os.path.dirname(steam_exe))
    for subkey in (r"SOFTWARE\WOW6432Node\Valve\Steam", r"SOFTWARE\Valve\Steam"):
        install_path = read_value(winreg.HKEY_LOCAL_MACHINE, subkey, "InstallPath")
        if install_path:
            paths.append(install_path)
    return paths


def _looks_like_steam_root(path: str) -> bool:
    """True for a folder that can hold steamapps/appcache (or is a library)."""
    if not path or not os.path.isdir(path):
        return False
    return any(
        os.path.exists(os.path.join(path, name))
        for name in ("steamapps", "appcache", "steam.exe", "Steam.exe")
    )


def _looks_like_primary_root(path: str) -> bool:
    """True for a full Steam installation root, not merely a library folder."""
    if not path or not os.path.isdir(path):
        return False
    return any(
        os.path.exists(os.path.join(path, name))
        for name in ("steam.exe", "Steam.exe", "appcache", os.path.join("steamapps", "libraryfolders.vdf"))
    )


def find_steam_roots(explicit: Optional[Iterable[str]] = None) -> list[str]:
    """Return existing Steam root directories (explicit paths win)."""
    explicit_list = [os.path.abspath(os.path.expanduser(p)) for p in (explicit or []) if p]
    if explicit_list:
        roots = [p for p in explicit_list if _looks_like_steam_root(p)]
        if not roots:
            raise SteamNotFoundError(
                "Указанный путь не похож на установку Steam (нет steamapps/appcache/steam.exe): "
                + ", ".join(explicit_list)
            )
        return roots
    candidates: list[str] = []
    env_root = os.environ.get("STEAM_PATH")
    if env_root:
        candidates.append(env_root)
    candidates.extend(_registry_steam_paths())
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), "C:\\"):
            if base:
                candidates.append(os.path.join(base, "Steam"))
        for drive in "DEFGH":
            candidates.append(f"{drive}:\\Steam")
    else:
        candidates.extend(
            [
                os.path.expanduser("~/.steam/steam"),
                os.path.expanduser("~/.local/share/Steam"),
                os.path.expanduser("~/.var/app/com.valvesoftware.Steam/.local/share/Steam"),
            ]
        )
    strong: list[str] = []
    weak: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        if not cand:
            continue
        norm = os.path.normpath(cand.replace("/", os.sep))
        key = os.path.normcase(norm)
        if key in seen:
            continue
        if _looks_like_primary_root(norm):
            seen.add(key)
            strong.append(os.path.abspath(norm))
        elif _looks_like_steam_root(norm):
            seen.add(key)
            weak.append(os.path.abspath(norm))
    # Library folders are found through libraryfolders.vdf of the real root;
    # use them only when no full Steam root could be located.
    return strong if strong else weak


def get_libraries(steam_root: str) -> list[str]:
    """Return all library folders for a Steam root (the root itself first)."""
    steam_root = os.path.abspath(steam_root)
    libraries: list[str] = [steam_root]
    seen = {os.path.normcase(os.path.normpath(steam_root))}
    vdf_path = os.path.join(steam_root, "steamapps", "libraryfolders.vdf")
    if not os.path.isfile(vdf_path):
        vdf_path = os.path.join(steam_root, "config", "libraryfolders.vdf")
    if os.path.isfile(vdf_path):
        try:
            with open(vdf_path, "r", encoding="utf-8", errors="replace") as fh:
                data = parse_vdf(fh.read())
        except (OSError, ValueError):
            data = {}
        folders = _vdf_get(data, "libraryfolders")
        if isinstance(folders, dict):
            # Modern format: "0" { "path" "D:\\SteamLibrary" "apps" {...} }
            for key, value in folders.items():
                path: Optional[str] = None
                if isinstance(value, dict):
                    raw = _vdf_get(value, "path")
                    if isinstance(raw, str):
                        path = raw
                elif isinstance(value, str):
                    # Legacy format: "1" "D:\\SteamLibrary"
                    path = value
                if path:
                    norm = os.path.normpath(path.replace("/", os.sep))
                    k = os.path.normcase(norm)
                    if k not in seen and os.path.isdir(norm):
                        seen.add(k)
                        libraries.append(os.path.abspath(norm))
    return libraries


# ======================================================================
# Schemas and manifests
# ======================================================================
def quick_gamename(data: bytes) -> str:
    """Extract the root ``gamename`` string without parsing the whole file."""
    marker = b"\x01gamename\x00"
    idx = data.find(marker)
    if idx < 0:
        return ""
    start = idx + len(marker)
    end = data.find(b"\x00", start)
    if end < 0:
        return ""
    raw = data[start:end]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def scan_schema_file(path: str) -> dict[str, Any]:
    """Cheap header scan of a schema file (no full parse)."""
    with open(path, "rb") as fh:
        data = fh.read()
    name = os.path.basename(path)
    m = SCHEMA_FILE_RE.match(name)
    app_id = m.group(1) if m else ""
    has_stats = b"\x00stats\x00" in data
    return {
        "schema_path": os.path.abspath(path),
        "schema_filename": name,
        "app_id": app_id,
        "gamename": quick_gamename(data),
        "size": len(data),
        "has_stats": has_stats,
        "likely_has_achievements": has_stats and b"\x00bits\x00" in data and b"\x00display\x00" in data,
    }


def parse_appmanifest(path: str) -> dict[str, Any]:
    """Parse ``appmanifest_<app_id>.acf`` into a small dictionary."""
    result: dict[str, Any] = {"app_id": "", "name": "", "installdir": "", "library_path": "", "state_flags": 0}
    m = re.search(r"appmanifest_(\d+)\.acf$", os.path.basename(path), re.IGNORECASE)
    if m:
        result["app_id"] = m.group(1)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = parse_vdf(fh.read())
    except (OSError, ValueError):
        return result
    app_state = _vdf_get(data, "AppState")
    if isinstance(app_state, dict):
        appid = _vdf_get(app_state, "appid")
        if appid:
            result["app_id"] = str(appid)
        result["name"] = str(_vdf_get(app_state, "name", "") or "")
        result["installdir"] = str(_vdf_get(app_state, "installdir", "") or "")
        try:
            result["state_flags"] = int(str(_vdf_get(app_state, "StateFlags", "0") or "0"))
        except ValueError:
            result["state_flags"] = 0
        result["size_on_disk"] = str(_vdf_get(app_state, "SizeOnDisk", "") or "")
    return result


@dataclass
class SteamGame:
    app_id: str
    name: str
    schema_path: Optional[str] = None
    schema_filename: str = ""
    gamename: str = ""
    installed: bool = False
    install_dir: str = ""
    library_path: str = ""
    has_stats: bool = False
    likely_has_achievements: bool = False
    schema_size: int = 0
    source: str = ""

    @property
    def has_schema(self) -> bool:
        return bool(self.schema_path and os.path.isfile(self.schema_path))

    def display_name(self) -> str:
        return f"{self.name} — {self.app_id}" if self.name else f"App {self.app_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "name": self.name,
            "gamename": self.gamename,
            "schema_path": self.schema_path,
            "schema_filename": self.schema_filename,
            "installed": self.installed,
            "install_dir": self.install_dir,
            "library_path": self.library_path,
            "has_schema": self.has_schema,
            "has_stats": self.has_stats,
            "likely_has_achievements": self.likely_has_achievements,
            "schema_size": self.schema_size,
            "source": self.source,
        }


class SteamDiscovery:
    """Discovers Steam libraries, installed games and cached achievement schemas."""

    def __init__(self, steam_roots: Optional[Iterable[str]] = None):
        self.steam_roots = find_steam_roots(steam_roots)
        self.libraries: list[str] = []
        seen: set[str] = set()
        for root in self.steam_roots:
            for lib in get_libraries(root):
                key = os.path.normcase(os.path.normpath(lib))
                if key not in seen:
                    seen.add(key)
                    self.libraries.append(lib)
            # Also add the root itself even if it has no steamapps (stats only).
            key = os.path.normcase(os.path.normpath(root))
            if key not in seen:
                seen.add(key)
                self.libraries.append(root)
        self.stats_dirs: list[str] = []
        for root in self.steam_roots:
            for candidate in (
                os.path.join(root, "appcache", "stats"),
                os.path.join(root, "steamapps", "appcache", "stats"),
            ):
                if os.path.isdir(candidate) and candidate not in self.stats_dirs:
                    self.stats_dirs.append(candidate)
        for lib in self.libraries:
            candidate = os.path.join(lib, "appcache", "stats")
            if os.path.isdir(candidate) and candidate not in self.stats_dirs:
                self.stats_dirs.append(candidate)
        self._games: Optional[list[SteamGame]] = None

    # ------------------------------------------------------------------
    @property
    def primary_root(self) -> str:
        return self.steam_roots[0] if self.steam_roots else ""

    def installed_manifests(self) -> dict[str, dict[str, Any]]:
        manifests: dict[str, dict[str, Any]] = {}
        for lib in self.libraries:
            steamapps = os.path.join(lib, "steamapps")
            if not os.path.isdir(steamapps):
                continue
            for path in glob.glob(os.path.join(steamapps, "appmanifest_*.acf")):
                info = parse_appmanifest(path)
                app_id = info.get("app_id") or ""
                if not app_id or app_id in manifests:
                    continue
                info["library_path"] = lib
                info["manifest_path"] = path
                if info.get("installdir"):
                    info["install_dir"] = os.path.join(lib, "steamapps", "common", info["installdir"])
                manifests[app_id] = info
        return manifests

    def schema_files(self) -> dict[str, str]:
        """Map App ID → schema path for all ``UserGameStatsSchema_*.bin`` files."""
        result: dict[str, str] = {}
        for directory in self.stats_dirs:
            if not os.path.isdir(directory):
                continue
            for path in sorted(glob.glob(os.path.join(directory, "UserGameStatsSchema_*.bin"))):
                m = SCHEMA_FILE_RE.match(os.path.basename(path))
                if not m:
                    continue
                app_id = m.group(1)
                if app_id not in result:
                    result[app_id] = os.path.abspath(path)
        return result

    def scan(self, *, include_without_schema: bool = False, rescan: bool = False) -> list[SteamGame]:
        """List games that have a cached schema (and optionally installed games without one)."""
        if self._games is not None and not rescan:
            games = self._games
            return [g for g in games if include_without_schema or g.has_schema]
        manifests = self.installed_manifests()
        schemas = self.schema_files()
        games: list[SteamGame] = []
        for app_id, path in schemas.items():
            try:
                info = scan_schema_file(path)
            except OSError:
                continue
            manifest = manifests.get(app_id)
            name = ""
            installed = False
            install_dir = ""
            library_path = ""
            if manifest:
                installed = True
                name = manifest.get("name") or ""
                install_dir = manifest.get("install_dir") or ""
                library_path = manifest.get("library_path") or ""
            schema_name = info.get("gamename") or ""
            games.append(
                SteamGame(
                    app_id=app_id,
                    name=name or schema_name or f"App {app_id}",
                    schema_path=path,
                    schema_filename=info.get("schema_filename") or os.path.basename(path),
                    gamename=schema_name,
                    installed=installed,
                    install_dir=install_dir,
                    library_path=library_path,
                    has_stats=bool(info.get("has_stats")),
                    likely_has_achievements=bool(info.get("likely_has_achievements")),
                    schema_size=int(info.get("size", 0)),
                    source="appmanifest+schema" if manifest else "schema",
                )
            )
        # The cache always contains the full picture; filtering happens below.
        for app_id, manifest in manifests.items():
            if app_id in schemas:
                continue
            games.append(
                SteamGame(
                    app_id=app_id,
                    name=manifest.get("name") or f"App {app_id}",
                    schema_path=None,
                    installed=True,
                    install_dir=manifest.get("install_dir") or "",
                    library_path=manifest.get("library_path") or "",
                    source="appmanifest",
                )
            )
        games.sort(key=lambda g: (0 if g.has_schema else 1, (g.name or "").casefold(), g.app_id))
        self._games = games
        return [g for g in games if include_without_schema or g.has_schema]

    def find_game(self, app_id: str) -> Optional[SteamGame]:
        for game in self.scan(include_without_schema=True):
            if game.app_id == str(app_id):
                return game
        return None

    def summary(self) -> dict[str, Any]:
        games = self.scan(include_without_schema=True)
        return {
            "steam_roots": list(self.steam_roots),
            "libraries": list(self.libraries),
            "stats_dirs": list(self.stats_dirs),
            "schemas": sum(1 for g in games if g.has_schema),
            "installed_without_schema": sum(1 for g in games if not g.has_schema),
            "games_with_achievement_schema": sum(
                1 for g in games if g.has_schema and g.likely_has_achievements
            ),
        }


def resolve_schema_path(spec: str, discovery: Optional[SteamDiscovery] = None) -> str:
    """Resolve an App ID or file path to an existing schema file path."""
    if not spec:
        raise ValueError("Не указан путь к схеме или App ID")
    expanded = os.path.abspath(os.path.expanduser(spec))
    if os.path.isfile(expanded):
        return expanded
    if _APP_ID_RE.match(spec.strip()):
        app_id = spec.strip()
        errors: list[str] = []
        if discovery is None:
            try:
                discovery = SteamDiscovery()
            except SteamNotFoundError as exc:
                errors.append(str(exc))
                discovery = None
        if discovery is not None:
            game = discovery.find_game(app_id)
            if game is not None and game.schema_path and os.path.isfile(game.schema_path):
                return game.schema_path
            if game is not None and not game.schema_path:
                raise FileNotFoundError(
                    f"Игра {game.name} (App ID {app_id}) установлена, но схема достижений "
                    "UserGameStatsSchema не найдена в appcache\\stats. Запустите игру и Steam, "
                    "чтобы Steam загрузил схему, либо укажите путь к .bin-файлу вручную."
                )
        raise FileNotFoundError(f"Схема для App ID {app_id} не найдена" + (": " + "; ".join(errors) if errors else ""))
    raise FileNotFoundError(f"Файл схемы не найден: {expanded}")
