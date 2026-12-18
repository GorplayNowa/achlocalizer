"""Shared pytest fixtures: synthetic schemas and real Steam samples (if present)."""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
TESTS = os.path.dirname(os.path.abspath(__file__))
for _p in (SRC, TESTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from helpers import build_demo_schema, build_schema  # noqa: E402

STEAM_STATS_DIRS = [
    os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Steam", "appcache", "stats"),
    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Steam", "appcache", "stats"),
]


def steam_schema_path(app_id: str):
    """Return path to a real Steam schema for tests, or None when unavailable."""
    for directory in STEAM_STATS_DIRS:
        candidate = os.path.join(directory, f"UserGameStatsSchema_{app_id}.bin")
        if os.path.isfile(candidate):
            return candidate
    return None


@pytest.fixture(autouse=True)
def _isolate_guard_store(tmp_path, monkeypatch):
    """Keep tests from writing to the real installed-translations store / guard log."""
    monkeypatch.setenv("ACHLOC_INSTALLED_DIR", str(tmp_path / "achloc_installed"))
    monkeypatch.setenv("ACHLOC_GUARD_LOG", str(tmp_path / "achloc_guard.log"))


@pytest.fixture(scope="session")
def real_steam_available() -> bool:
    return steam_schema_path("620") is not None


@pytest.fixture
def demo_bytes() -> bytes:
    return build_demo_schema()


@pytest.fixture
def demo_schema_path(tmp_path, demo_bytes):
    path = tmp_path / "UserGameStatsSchema_999001.bin"
    path.write_bytes(demo_bytes)
    return str(path)


@pytest.fixture
def legacy_schema_path(tmp_path):
    data = build_schema(
        app_id="999002",
        gamename="Legacy Strings Game (synthetic)",
        version="1108170007",
        version_as_int=False,
        achievements=[
            {
                "name": "ACH_LEGACY_ONE",
                "legacy": True,
                "title": {"english": "Old Title"},
                "desc": {"english": "Old description as plain string."},
                "hidden": 0,
            },
            {
                "name": "ACH_MODERN_ONE",
                "title": {"english": "Modern Title"},
                "desc": {"english": "Modern description."},
                "hidden": 0,
            },
        ],
    )
    path = tmp_path / "UserGameStatsSchema_999002.bin"
    path.write_bytes(data)
    return str(path)


def make_schema(**kwargs) -> bytes:
    return build_schema(**kwargs)


def make_demo(**kwargs) -> bytes:
    return build_demo_schema(**kwargs)
