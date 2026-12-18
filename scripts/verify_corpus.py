#!/usr/bin/env python3
"""Read-only verification of every real Steam achievement schema on this PC.

For each ``UserGameStatsSchema_*.bin`` in Steam's ``appcache/stats``:

* parse the binary KeyValues document;
* re-serialize it and require the result to be **byte-identical**;
* extract the achievement model and collect statistics.

Nothing is written anywhere.  Exit code 1 if any file fails.

Usage::

    python scripts/verify_corpus.py [--steam PATH] [--json]
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from achlocalizer.core.kv import KVParseError, parse_kv_binary, serialize_kv_binary  # noqa: E402
from achlocalizer.core.schema import SteamSchema  # noqa: E402
from achlocalizer.steam.discovery import SCHEMA_FILE_RE, SteamDiscovery, SteamNotFoundError  # noqa: E402


def verify_corpus(schema_paths: list[str]) -> dict:
    started = time.time()
    result = {
        "files": 0,
        "lossless_roundtrip": 0,
        "parsed_with_achievements": 0,
        "parsed_empty_schema": 0,
        "achievements": 0,
        "groups": 0,
        "non_utf8_strings": 0,
        "legacy_display_achievements": 0,
        "max_achievements_single_file": 0,
        "max_achievements_app": "",
        "files_with_groups": 0,
        "failures": [],
        "elapsed_seconds": 0.0,
    }
    for path in schema_paths:
        result["files"] += 1
        name = os.path.basename(path)
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            doc = parse_kv_binary(data)
            rebuilt = serialize_kv_binary(doc)
            if rebuilt != data:
                result["failures"].append({"file": name, "error": "serializer is not byte-identical"})
                continue
            result["lossless_roundtrip"] += 1
            schema = SteamSchema(doc, path=path)
            if schema.achievements:
                result["parsed_with_achievements"] += 1
            else:
                result["parsed_empty_schema"] += 1
            n = len(schema.achievements)
            result["achievements"] += n
            result["groups"] += len(schema.groups)
            if schema.groups:
                result["files_with_groups"] += 1
            result["non_utf8_strings"] += len(schema.non_utf8_strings())
            result["legacy_display_achievements"] += sum(
                1 for a in schema.achievements if a.title.kind == "legacy_string" or a.desc.kind == "legacy_string"
            )
            if n > result["max_achievements_single_file"]:
                result["max_achievements_single_file"] = n
                result["max_achievements_app"] = f"{schema.app_id} ({schema.gamename})"
        except KVParseError as exc:
            result["failures"].append({"file": name, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - report and continue
            result["failures"].append({"file": name, "error": f"{type(exc).__name__}: {exc}"})
    result["elapsed_seconds"] = round(time.time() - started, 2)
    result["ok"] = not result["failures"] and result["files"] > 0
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--steam", help="путь к папке Steam (по умолчанию определяется автоматически)")
    parser.add_argument("--json", action="store_true", help="вывод в JSON")
    parser.add_argument("--stats-dir", help="папка с UserGameStatsSchema_*.bin (вместо автоопределения)")
    args = parser.parse_args(argv)

    if args.stats_dir:
        schema_paths = sorted(glob.glob(os.path.join(args.stats_dir, "UserGameStatsSchema_*.bin")))
    else:
        try:
            discovery = SteamDiscovery([args.steam] if args.steam else None)
        except SteamNotFoundError as exc:
            print(f"Steam не найден: {exc}", file=sys.stderr)
            return 1
        schema_paths = []
        for directory in discovery.stats_dirs:
            for path in sorted(glob.glob(os.path.join(directory, "UserGameStatsSchema_*.bin"))):
                if SCHEMA_FILE_RE.match(os.path.basename(path)):
                    schema_paths.append(path)
        schema_paths = sorted(dict.fromkeys(schema_paths))
    result = verify_corpus(schema_paths)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Проверено файлов схем: {result['files']}")
        print(f"Побайтовая пересборка совпала: {result['lossless_roundtrip']} / {result['files']}")
        print(f"С достижениями: {result['parsed_with_achievements']}; без достижений: {result['parsed_empty_schema']}")
        print(f"Всего достижений: {result['achievements']}; групп: {result['groups']} (в {result['files_with_groups']} файлах)")
        print(f"Не-UTF-8 строк (сохранены как есть): {result['non_utf8_strings']}")
        print(f"Legacy-достижений (display строкой): {result['legacy_display_achievements']}")
        print(f"Максимум достижений в одном файле: {result['max_achievements_single_file']} — {result['max_achievements_app']}")
        print(f"Время: {result['elapsed_seconds']} с")
        if result["failures"]:
            print(f"ОШИБКИ ({len(result['failures'])}):")
            for failure in result["failures"][:30]:
                print(f"  {failure['file']}: {failure['error']}")
        else:
            print("Ошибок нет.")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
