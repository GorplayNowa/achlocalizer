"""Full-corpus lossless verification against every real schema installed on this PC.

Slow (~10 s for 1254 files), therefore opt-in::

    set ACHLOC_TEST_FULL_CORPUS=1
    python -m pytest tests/test_real_corpus.py

Also runnable directly: ``python scripts/verify_corpus.py``.
"""

from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from conftest import steam_schema_path  # noqa: E402
from verify_corpus import verify_corpus  # noqa: E402
from achlocalizer.core.kv import parse_kv_binary, serialize_kv_binary  # noqa: E402
from achlocalizer.core.schema import SteamSchema, validate_bytes  # noqa: E402
from achlocalizer.steam.discovery import SCHEMA_FILE_RE, SteamDiscovery  # noqa: E402

ENABLED = os.environ.get("ACHLOC_TEST_FULL_CORPUS") == "1" and steam_schema_path("620") is not None


@pytest.mark.skipif(not ENABLED, reason="set ACHLOC_TEST_FULL_CORPUS=1 (and install Steam) to run the full corpus check")
def test_every_real_schema_roundtrips_losslessly_and_parses():
    discovery = SteamDiscovery()
    paths = []
    for directory in discovery.stats_dirs:
        for name in sorted(os.listdir(directory)):
            if SCHEMA_FILE_RE.match(name):
                paths.append(os.path.join(directory, name))
    assert len(paths) > 1000
    result = verify_corpus(paths)
    assert result["ok"], result["failures"][:5]
    assert result["lossless_roundtrip"] == result["files"]
    assert result["failures"] == []
    assert result["parsed_with_achievements"] + result["parsed_empty_schema"] == result["files"]
    print(
        f"\ncorpus: {result['files']} files, {result['achievements']} achievements, "
        f"{result['groups']} groups, {result['non_utf8_strings']} non-UTF-8 strings, "
        f"{result['legacy_display_achievements']} legacy achievements, {result['elapsed_seconds']} s"
    )


@pytest.mark.skipif(steam_schema_path("620") is None, reason="real Steam not installed")
def test_validate_bytes_on_a_few_real_schemas():
    for app_id in ("620", "440", "8850", "480", "570"):
        path = steam_schema_path(app_id)
        if path is None:
            continue
        data = open(path, "rb").read()
        report = validate_bytes(data, path=path)
        assert report["ok"] is True, (app_id, report["errors"])
        assert report["lossless_roundtrip"] is True
        schema = SteamSchema(parse_kv_binary(data), path=path)
        assert schema.app_id == app_id
        assert serialize_kv_binary(parse_kv_binary(data)) == data
