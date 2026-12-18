"""Tests for Steam discovery on a fake Steam installation tree (no real Steam needed)."""

from __future__ import annotations

import os

import pytest

from conftest import steam_schema_path
from helpers import build_demo_schema, build_schema
from achlocalizer.steam.discovery import (
    SteamDiscovery,
    SteamNotFoundError,
    find_steam_roots,
    get_libraries,
    parse_appmanifest,
    parse_vdf,
    quick_gamename,
    resolve_schema_path,
    scan_schema_file,
)


def test_parse_vdf_modern_legacy_escapes_and_comments():
    text = r'''
    // comment line
    "libraryfolders"
    {
        "0"
        {
            "path"		"C:\\Program Files (x86)\\Steam"
            "label"		""
            "apps"
            {
                "620"		"123456"
                "440"		"789"
            }
        }
        "1"
        {
            "path"		"D:\\SteamLibrary"
            "contentid"		"123"
        }
    }
    '''
    data = parse_vdf(text)
    folders = data["libraryfolders"]
    assert folders["0"]["path"] == r"C:\Program Files (x86)\Steam"
    assert folders["0"]["apps"]["620"] == "123456"
    assert folders["1"]["path"] == r"D:\SteamLibrary"

    legacy = '"LibraryFolders"\n{\n\t"TimeNextStatsReport"\t\t"123"\n\t"1"\t\t"E:\\\\Games\\\\Steam"\n\t"2"\t\t"F:\\\\SteamLibrary"\n}\n'
    data2 = parse_vdf(legacy)
    lf = data2["LibraryFolders"]
    assert lf["TimeNextStatsReport"] == "123"
    assert lf["1"] == r"E:\Games\Steam"
    assert lf["2"] == r"F:\SteamLibrary"

    # quoted escapes and empty values
    data3 = parse_vdf('"AppState" { "name" "Quote \\"here\\" and \\\\ slash" "empty" "" }')
    assert data3["AppState"]["name"] == 'Quote "here" and \\ slash'
    assert data3["AppState"]["empty"] == ""


def test_parse_appmanifest_and_quick_gamename(tmp_path):
    acf = tmp_path / "appmanifest_620.acf"
    acf.write_text(
        '"AppState"\n{\n\t"appid"\t\t"620"\n\t"name"\t\t"Portal 2"\n\t"StateFlags"\t\t"4"\n'
        '\t"installdir"\t\t"Portal 2"\n\t"SizeOnDisk"\t\t"123456789"\n}\n',
        encoding="utf-8",
    )
    info = parse_appmanifest(str(acf))
    assert info["app_id"] == "620"
    assert info["name"] == "Portal 2"
    assert info["installdir"] == "Portal 2"
    assert info["state_flags"] == 4

    data = build_schema(app_id="999001", gamename="My Game — Ёж", achievements=[])
    assert quick_gamename(data) == "My Game — Ёж"
    assert quick_gamename(b"\x00nothing\x00") == ""


@pytest.fixture
def fake_steam(tmp_path):
    root = tmp_path / "Steam"
    stats = root / "appcache" / "stats"
    stats.mkdir(parents=True)
    (root / "steamapps").mkdir()
    lib2 = tmp_path / "Library2"
    (lib2 / "steamapps" / "common" / "Installed Game").mkdir(parents=True)

    # schema with achievements, not installed (no manifest)
    (stats / "UserGameStatsSchema_999001.bin").write_bytes(build_demo_schema())
    # schema whose manifest name must win over the schema's internal gamename
    (stats / "UserGameStatsSchema_999002.bin").write_bytes(
        build_schema(
            app_id="999002",
            gamename="Old Schema Name",
            achievements=[{"name": "ACH_X", "title": {"english": "X"}, "desc": {"english": "Y"}}],
        )
    )
    (lib2 / "steamapps" / "appmanifest_999002.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"999002"\n\t"name"\t\t"Installed Game"\n\t"StateFlags"\t\t"4"\n'
        '\t"installdir"\t\t"Installed Game"\n}\n',
        encoding="utf-8",
    )
    # installed game without any cached schema
    (lib2 / "steamapps" / "appmanifest_999099.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"999099"\n\t"name"\t\t"Just Installed"\n\t"StateFlags"\t\t"4"\n'
        '\t"installdir"\t\t"Just Installed"\n}\n',
        encoding="utf-8",
    )
    # schema without achievements
    (stats / "UserGameStatsSchema_999777.bin").write_bytes(
        build_schema(
            app_id="999777",
            gamename="No Achievements Game",
            achievements=[],
            extra_stats=[{"id": "5000", "type": "INT", "fields": {"name": "x"}}],
        )
    )
    # unrelated files that must be ignored by the scanner
    (stats / "UserGameStats_12345_620.bin").write_bytes(b"\x00not a schema\x00")
    (stats / "UserGameStatsSchema_notdigits.bin").write_bytes(b"\x00x\x00")

    root_str = str(root).replace("\\", "\\\\")
    lib_str = str(lib2).replace("\\", "\\\\")
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"' + root_str + '"\n\t\t"apps"\n\t\t{\n\t\t\t"999001"\t\t"1"\n\t\t}\n\t}\n'
        '\t"1"\n\t{\n\t\t"path"\t\t"' + lib_str + '"\n\t\t"apps"\n\t\t{\n\t\t\t"999002"\t\t"2"\n\t\t}\n\t}\n}\n',
        encoding="utf-8",
    )
    return root, lib2


def test_fake_steam_discovery(fake_steam, tmp_path):
    root, lib2 = fake_steam
    discovery = SteamDiscovery([str(root)])
    assert discovery.steam_roots == [str(root)]
    assert [os.path.normcase(p) for p in discovery.libraries] == [os.path.normcase(str(root)), os.path.normcase(str(lib2))]
    assert [os.path.normcase(p) for p in discovery.stats_dirs] == [os.path.normcase(str(root / "appcache" / "stats"))]

    games = discovery.scan()
    assert [g.app_id for g in games] == ["999001", "999002", "999777"] or {g.app_id for g in games} == {"999001", "999002", "999777"}
    by_id = {g.app_id: g for g in games}
    assert by_id["999001"].name == "Clockwork Citadel (synthetic)"
    assert by_id["999001"].installed is False
    assert by_id["999001"].likely_has_achievements is True
    assert by_id["999001"].source == "schema"
    assert by_id["999002"].name == "Installed Game"  # manifest name wins
    assert by_id["999002"].installed is True
    assert by_id["999002"].install_dir == str(lib2 / "steamapps" / "common" / "Installed Game")
    assert by_id["999002"].gamename == "Old Schema Name"
    assert by_id["999777"].name == "No Achievements Game"
    assert by_id["999777"].likely_has_achievements is False

    all_games = discovery.scan(include_without_schema=True)
    assert {g.app_id for g in all_games} == {"999001", "999002", "999777", "999099"}
    no_schema = [g for g in all_games if not g.has_schema]
    assert len(no_schema) == 1 and no_schema[0].app_id == "999099" and no_schema[0].name == "Just Installed"
    assert all_games.index(no_schema[0]) > [g.app_id for g in all_games].index("999777")  # no-schema games go last

    summary = discovery.summary()
    assert summary["schemas"] == 3
    assert summary["installed_without_schema"] == 1
    assert summary["games_with_achievement_schema"] == 2

    # resolve by App ID, by direct path, and clear errors
    assert os.path.samefile(resolve_schema_path("999001", discovery), str(root / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"))
    assert os.path.samefile(resolve_schema_path(str(root / "appcache" / "stats" / "UserGameStatsSchema_999777.bin"), discovery), str(root / "appcache" / "stats" / "UserGameStatsSchema_999777.bin"))
    with pytest.raises(FileNotFoundError) as excinfo:
        resolve_schema_path("999099", discovery)
    assert "установлена" in str(excinfo.value) and "999099" in str(excinfo.value)
    with pytest.raises(FileNotFoundError):
        resolve_schema_path("123456", discovery)
    with pytest.raises(FileNotFoundError):
        resolve_schema_path(str(tmp_path / "missing.bin"), discovery)
    with pytest.raises(ValueError):
        resolve_schema_path("", discovery)

    info = scan_schema_file(str(root / "appcache" / "stats" / "UserGameStatsSchema_999001.bin"))
    assert info["app_id"] == "999001"
    assert info["gamename"] == "Clockwork Citadel (synthetic)"
    assert info["has_stats"] and info["likely_has_achievements"]


def test_find_steam_roots_explicit_validation(fake_steam, tmp_path):
    root, _lib2 = fake_steam
    assert find_steam_roots([str(root)]) == [str(root)]
    with pytest.raises(SteamNotFoundError):
        find_steam_roots([str(tmp_path / "definitely-not-steam")])
    # a library folder (steamapps only) is accepted as an explicit extra root
    lib2 = tmp_path / "Library2"
    assert find_steam_roots([str(lib2)]) == [str(lib2)]


def test_get_libraries_on_missing_vdf(tmp_path):
    solo = tmp_path / "SoloSteam"
    (solo / "steamapps").mkdir(parents=True)
    assert get_libraries(str(solo)) == [str(solo)]


@pytest.mark.skipif(steam_schema_path("620") is None, reason="real Steam not installed")
def test_real_steam_discovery_smoke():
    discovery = SteamDiscovery()
    assert discovery.steam_roots
    games = discovery.scan()
    assert len(games) > 100
    by_id = {g.app_id: g for g in games}
    assert "620" in by_id
    assert by_id["620"].name
    assert by_id["620"].schema_path and os.path.isfile(by_id["620"].schema_path)
    assert os.path.samefile(resolve_schema_path("620", discovery), by_id["620"].schema_path)
