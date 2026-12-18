"""Tests for game artwork and achievement icon discovery/caching (no real network)."""

from __future__ import annotations

import json
import os
import urllib.error

import pytest

from achlocalizer.steam import artwork
from achlocalizer.steam.artwork import (
    ArtworkError,
    GameArtwork,
    achievement_icon_for,
    app_art_dir,
    cached_game_art,
    clear_artwork_cache,
    default_artwork_root,
    direct_cdn_icon_url,
    download_achievement_icon,
    download_direct_cdn_icon,
    fetch_steam_schema_icons,
    fetch_steamgriddb_art,
    find_local_game_art,
    is_hash_icon_file,
    load_achievement_icon_map,
    load_game_art,
)


def _touch(path, data: bytes = b"img") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return str(path)


def _http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "error", {}, None)  # type: ignore[arg-type]


def test_default_artwork_root_and_app_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("ACHLOC_ARTWORK_DIR", str(tmp_path / "custom"))
    assert default_artwork_root() == str(tmp_path / "custom")
    monkeypatch.delenv("ACHLOC_ARTWORK_DIR")
    assert "AchLocalizer" in default_artwork_root() or "achlocalizer" in default_artwork_root()
    assert app_art_dir(str(tmp_path), "620") == str(tmp_path / "620")


def test_find_local_game_art_root_and_subfolders(tmp_path):
    lib = tmp_path / "librarycache"
    # Portal 2 style: hero lives in a hash-named subfolder, icon is a hash-named jpg.
    d620 = lib / "620"
    _touch(str(d620 / "25a5a16b2423bf7487ac5340b5b0948cef48c5f8.jpg"))
    _touch(str(d620 / "logo.png"))
    _touch(str(d620 / "library_600x900.jpg"))
    _touch(str(d620 / "a58588d857b8683f8065e55f97ab82ad8a945c51" / "library_hero.jpg"))
    _touch(str(d620 / "faffc0f560786e2f05104a8d2fac837c6969bf13" / "library_header.jpg"))
    _touch(str(d620 / "a58588d857b8683f8065e55f97ab82ad8a945c51" / "library_hero_blur.jpg"))
    art = find_local_game_art("620", str(lib))
    assert art.source == "librarycache"
    assert art.icon.endswith("25a5a16b2423bf7487ac5340b5b0948cef48c5f8.jpg")
    assert art.logo.endswith("logo.png")
    assert art.cover.endswith("library_600x900.jpg")
    assert art.hero.endswith(os.path.join("a58588d857b8683f8065e55f97ab82ad8a945c51", "library_hero.jpg"))
    assert art.header.endswith(os.path.join("faffc0f560786e2f05104a8d2fac837c6969bf13", "library_header.jpg"))
    assert art.best_background() == art.hero

    # Press Any Button style: everything at the root, icon named with a hash.
    d2 = lib / "1448030"
    _touch(str(d2 / "ac1f3f969a1165b97a10893ada4bcffacdaa0d46.jpg"))
    _touch(str(d2 / "header.jpg"))
    _touch(str(d2 / "library_hero.jpg"))
    _touch(str(d2 / "library_600x900.jpg"))
    _touch(str(d2 / "logo.png"))
    art2 = find_local_game_art("1448030", str(lib))
    assert art2.best_background().endswith("library_hero.jpg")
    assert art2.icon.endswith("ac1f3f969a1165b97a10893ada4bcffacdaa0d46.jpg")
    assert art2.missing_wide_assets() == []

    # Missing directory / missing librarycache -> empty, never raises.
    assert find_local_game_art("999999", str(lib)).source == ""
    assert find_local_game_art("620", None).source == ""
    assert find_local_game_art("620", str(tmp_path / "nope")).source == ""


def test_cached_game_art_and_load_game_art_merge(tmp_path):
    lib = tmp_path / "librarycache"
    d620 = lib / "620"
    _touch(str(d620 / "hashicon.jpg"))
    _touch(str(d620 / "logo.png"))
    art_root = tmp_path / "artwork"
    # cached: hero (from SteamGridDB earlier) + cover; no logo
    _touch(str(art_root / "620" / "hero.png"))
    _touch(str(art_root / "620" / "cover.jpg"))
    cached = cached_game_art("620", str(art_root))
    assert cached.source == "cache"
    assert cached.hero.endswith("hero.png") and cached.cover.endswith("cover.jpg")
    assert cached.logo is None

    merged = load_game_art("620", str(lib), str(art_root))
    assert merged.source == "librarycache+cache"
    assert merged.logo.endswith("logo.png")        # local Steam asset wins
    assert merged.icon.endswith("hashicon.jpg")
    assert merged.hero.endswith("hero.png")        # gap filled from cache
    assert merged.cover.endswith("cover.jpg")
    assert merged.best_background().endswith("hero.png")

    # cache only (schema file outside Steam, no librarycache)
    only = load_game_art("620", None, str(art_root))
    assert only.source == "cache" and only.hero.endswith("hero.png") and only.logo is None
    # cover is used as the header background when there is no hero
    art = GameArtwork(app_id="1", cover=_touch(str(tmp_path / "cover.jpg")))
    assert art.best_background() == art.cover


def test_achievement_icons_local_lookup_and_meta(tmp_path):
    root = tmp_path / "artwork"
    ach_dir = root / "620" / "achievements"
    _touch(str(ach_dir / "ACH_BY_NAME.png"))
    _touch(str(ach_dir / "schema_icon_file.jpg"))
    # meta map: downloaded by URL basename
    meta = {
        "ACH_REMOTE": {"icon": "https://cdn.example/abc123.jpg", "icongray": "https://cdn.example/abc123_gray.jpg"},
        "ACH_GRAY_ONLY": {"icongray": "https://cdn.example/only_gray.jpg"},
    }
    _touch(str(ach_dir / "abc123.jpg"))
    _touch(str(ach_dir / "only_gray.jpg"))

    assert achievement_icon_for("620", str(root), "ACH_BY_NAME", "", meta=meta).endswith("ACH_BY_NAME.png")
    assert achievement_icon_for("620", str(root), "ANY_API_NAME", "schema_icon_file.jpg", meta=meta).endswith("schema_icon_file.jpg")
    assert achievement_icon_for("620", str(root), "ACH_REMOTE", "", meta=meta).endswith("abc123.jpg")
    # gray requested but gray file missing -> falls back to the normal icon file
    assert achievement_icon_for("620", str(root), "ACH_REMOTE", "", gray=True, meta=meta).endswith("abc123.jpg")
    # normal missing but gray-only entry exists -> returns the available file
    assert achievement_icon_for("620", str(root), "ACH_GRAY_ONLY", "", meta=meta).endswith("only_gray.jpg")
    assert achievement_icon_for("620", str(root), "UNKNOWN", "missing.jpg", meta=meta) is None
    assert achievement_icon_for("620", str(tmp_path / "empty_root"), "ACH_BY_NAME") is None
    # meta=None loads the saved map from disk
    assert achievement_icon_for("620", str(root), "ACH_REMOTE") is None  # nothing saved yet


def test_download_achievement_icon_and_clear_cache(tmp_path):
    root = tmp_path / "artwork"
    calls: list[str] = []

    def fake_download(url, headers=None, timeout=20.0):
        calls.append(url)
        return b"IMAGE:" + url.encode()

    path = download_achievement_icon(
        "620", str(root), "https://cdn.example/images/abc.jpg?x=1", http_download=fake_download
    )
    assert path.endswith(os.path.join("620", "achievements", "abc.jpg"))
    assert open(path, "rb").read() == b"IMAGE:https://cdn.example/images/abc.jpg?x=1"
    # second call uses the cache (no new download)
    path2 = download_achievement_icon(
        "620", str(root), "https://cdn.example/images/abc.jpg?x=1", http_download=fake_download
    )
    assert path2 == path and len(calls) == 1

    with pytest.raises(ArtworkError):
        download_achievement_icon("620", str(root), "https://cdn.example/empty.jpg", http_download=lambda *a, **k: b"")

    _touch(str(root / "620" / "hero.jpg"))
    _touch(str(root / "440" / "logo.png"))
    assert clear_artwork_cache(str(root), "620") == 2  # abc.jpg + hero.jpg
    assert not (root / "620").exists() and (root / "440").exists()
    assert clear_artwork_cache(str(root)) >= 1
    assert not (root / "440").exists()


def test_fetch_steam_schema_icons_mapping_and_download(tmp_path):
    root = tmp_path / "artwork"
    requested: list[str] = []

    def fake_json(url, headers=None, timeout=10.0):
        requested.append(url)
        return {
            "game": {
                "gameName": "Portal 2",
                "availableGameStats": {
                    "achievements": [
                        {"name": "ACH_A", "icon": "https://cdn.example/a.jpg", "icongray": "https://cdn.example/a_g.jpg"},
                        {"apiname": "ACH_B", "icon": "https://cdn.example/b.jpg"},
                        {"name": "", "icon": "https://cdn.example/skip.jpg"},
                        {"name": "ACH_NO_ICON"},
                    ]
                },
            }
        }

    def fake_download(url, headers=None, timeout=20.0):
        return b"DATA:" + url.encode()

    mapping = fetch_steam_schema_icons(
        "620", "KEY123", str(root), http_json=fake_json, http_download=fake_download, download_icons=True
    )
    assert set(mapping) == {"ACH_A", "ACH_B"}
    assert mapping["ACH_A"]["icon"].endswith("a.jpg")
    assert mapping["ACH_B"] == {"icon": "https://cdn.example/b.jpg"}
    saved = json.loads((root / "620" / "achievement_icons.json").read_text(encoding="utf-8"))
    assert saved["achievements"]["ACH_A"]["icongray"].endswith("a_g.jpg")
    assert load_achievement_icon_map("620", str(root)) == mapping
    # URL has key and appid, no accidental key in saved metadata
    assert "KEY123" in requested[0] and "appid=620" in requested[0]
    assert "KEY123" not in (root / "620" / "achievement_icons.json").read_text(encoding="utf-8")
    # downloaded icons are resolvable now
    ach_dir = root / "620" / "achievements"
    assert (ach_dir / "a.jpg").is_file() and (ach_dir / "a_g.jpg").is_file() and (ach_dir / "b.jpg").is_file()
    assert achievement_icon_for("620", str(root), "ACH_A").endswith("a.jpg")
    # without download_icons only the map is written
    root2 = tmp_path / "artwork2"
    fetch_steam_schema_icons("620", "KEY123", str(root2), http_json=fake_json)
    assert (root2 / "620" / "achievement_icons.json").is_file()
    assert not (root2 / "620" / "achievements").exists()


def test_fetch_steam_schema_icons_errors(tmp_path):
    root = tmp_path / "artwork"
    with pytest.raises(ArtworkError):
        fetch_steam_schema_icons("620", "", str(root))

    def unauthorized(url, headers=None, timeout=10.0):
        raise _http_error(url, 403)

    with pytest.raises(ArtworkError) as excinfo:
        fetch_steam_schema_icons("620", "BAD", str(root), http_json=unauthorized)
    assert "403" in str(excinfo.value)

    def network_down(url, headers=None, timeout=10.0):
        raise urllib.error.URLError("offline")

    with pytest.raises(ArtworkError) as excinfo2:
        fetch_steam_schema_icons("620", "KEY", str(root), http_json=network_down)
    assert "недоступен" in str(excinfo2.value)

    with pytest.raises(ArtworkError):
        fetch_steam_schema_icons("620", "KEY", str(root), http_json=lambda *a, **k: {"game": {}})

    with pytest.raises(ArtworkError):
        fetch_steam_schema_icons("620", "KEY", str(root), http_json=lambda *a, **k: "not json")


def test_fetch_steamgriddb_art_and_errors(tmp_path):
    root = tmp_path / "artwork"
    calls: list[tuple[str, str]] = []

    def fake_json(url, headers=None, timeout=10.0):
        assert headers == {"Authorization": "Bearer TOKEN"}
        calls.append((url, headers["Authorization"]))
        if "/heroes/steam/" in url:
            return {"success": True, "data": [
                {"url": "https://cdn2.steamgriddb.com/hero/anim.webp", "type": "animated"},
                {"url": "https://cdn2.steamgriddb.com/hero/office.png", "type": "static", "style": "official", "mime": "image/png"},
            ]}
        if "/logos/steam/" in url:
            return {"success": True, "data": [{"url": "https://cdn2.steamgriddb.com/logo/logo.webp", "mime": "image/webp"}]}
        if "/icons/steam/" in url:
            return {"success": True, "data": []}
        if "/grids/steam/" in url:
            assert "dimensions=600x900" in url
            return {"success": True, "data": [{"url": "https://cdn2.steamgriddb.com/grid/cover.jpg", "mime": "image/jpeg"}]}
        raise AssertionError("unexpected url " + url)

    downloads: list[str] = []

    def fake_download(url, headers=None, timeout=20.0):
        downloads.append(url)
        return b"SGDB:" + url.encode()

    result = fetch_steamgriddb_art(
        "620", "TOKEN", str(root), http_json=fake_json, http_download=fake_download
    )
    assert result["provider"] == "steamgriddb"
    assert set(result["downloaded"]) == {"hero", "logo", "cover"}  # no icons available -> simply skipped
    assert result["errors"] == []
    assert all(auth == "Bearer TOKEN" for _u, auth in calls) and len(calls) == 4
    assert (root / "620" / "hero.png").read_bytes().startswith(b"SGDB:https://cdn2.steamgriddb.com/hero/office.png")
    assert (root / "620" / "logo.webp").is_file() and (root / "620" / "cover.jpg").is_file()
    cached = cached_game_art("620", str(root))
    assert cached.hero.endswith("hero.png") and cached.logo.endswith("logo.webp") and cached.cover.endswith("cover.jpg")
    assert cached.best_background().endswith("hero.png")

    with pytest.raises(ArtworkError):
        fetch_steamgriddb_art("620", "", str(root))

    def unauthorized(url, headers=None, timeout=10.0):
        raise _http_error(url, 401)

    root2 = tmp_path / "artwork2"
    with pytest.raises(ArtworkError) as excinfo:
        fetch_steamgriddb_art("620", "BAD", str(root2), http_json=unauthorized)
    assert "401" in str(excinfo.value)

    # API reachable but the game simply has no assets -> no exception, empty result
    empty = fetch_steamgriddb_art(
        "999999", "TOKEN", str(root2), http_json=lambda *a, **k: {"success": True, "data": []}, http_download=fake_download
    )
    assert empty["downloaded"] == {} and empty["errors"] == []

    # asset download failure is collected; nothing downloaded + errors -> raise
    def failing_download(url, headers=None, timeout=20.0):
        raise OSError("disk full")

    with pytest.raises(ArtworkError) as excinfo2:
        fetch_steamgriddb_art("620", "TOKEN", str(tmp_path / "artwork3"), http_json=fake_json, http_download=failing_download)
    assert "не удалось скачать" in str(excinfo2.value)


def test_direct_cdn_icons_for_modern_schemas(tmp_path):
    import os
    from achlocalizer.steam.artwork import STEAM_CDN_ICON_BASE

    hash_name = "db8a15d2e306fcbda14b011100f3e46a2f14e970.jpg"
    assert is_hash_icon_file(hash_name)
    assert is_hash_icon_file("a" * 40 + ".png")
    assert not is_hash_icon_file("SURVIVE_CONTAINER_RIDE.jpg")
    assert not is_hash_icon_file("first_step.jpg")
    assert not is_hash_icon_file(None)
    url = direct_cdn_icon_url("925950", hash_name)
    assert url == f"{STEAM_CDN_ICON_BASE}/925950/{hash_name}"
    assert direct_cdn_icon_url("620", "SURVIVE_CONTAINER_RIDE.jpg") is None
    assert direct_cdn_icon_url("../925950", hash_name) is None  # App ID must be digits

    calls: list[str] = []

    def fake_download(url, headers=None, timeout=20.0):
        calls.append(url)
        return b"CDN-ICON"

    root = tmp_path / "artwork"
    path = download_direct_cdn_icon("925950", str(root), hash_name, http_download=fake_download)
    assert path is not None and path.endswith(os.path.join("925950", "achievements", hash_name))
    assert open(path, "rb").read() == b"CDN-ICON"
    assert calls == [url]
    # cached: no second request
    assert download_direct_cdn_icon("925950", str(root), hash_name, http_download=fake_download) == path
    assert len(calls) == 1
    # old-style icon names are ignored (no network)
    assert download_direct_cdn_icon("620", str(root), "SURVIVE_CONTAINER_RIDE.jpg", http_download=fake_download) is None
    assert len(calls) == 1
    # the downloaded file is picked up by the icon lookup through the schema icon name
    assert achievement_icon_for("925950", str(root), "FROG_FAN", hash_name, meta={}) == path
    with pytest.raises(ArtworkError):
        download_direct_cdn_icon("925950", str(tmp_path / "other"), "0" * 40 + ".jpg", http_download=lambda *a, **k: b"")
