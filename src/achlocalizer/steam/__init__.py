"""Steam discovery (registry, libraries, appcache stats, app manifests)."""

from .discovery import (
    SteamDiscovery,
    SteamGame,
    SteamNotFoundError,
    find_steam_roots,
    get_libraries,
    parse_appmanifest,
    parse_vdf,
    resolve_schema_path,
)

__all__ = [
    "SteamDiscovery",
    "SteamGame",
    "SteamNotFoundError",
    "find_steam_roots",
    "get_libraries",
    "parse_appmanifest",
    "parse_vdf",
    "resolve_schema_path",
]
