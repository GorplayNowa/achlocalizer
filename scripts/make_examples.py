#!/usr/bin/env python3
"""Regenerate the ``examples/`` folder.

* synthetic anonymized schemas (app IDs 999001 / 999002), a partial Russian
  project, CSV/wide-CSV/YAML exports and a verified built binary;
* a real example based on the local Steam schema of a small game that has no
  Russian in its schema (App ID 1448030, "Press Any Button") — only generated
  when that schema is present in the installed Steam cache.

Usage::

    python scripts/make_examples.py [--real-app 1448030]
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
TESTS = os.path.join(ROOT, "tests")
for _p in (SRC, TESTS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from helpers import build_demo_schema, build_schema  # noqa: E402
from achlocalizer.core.backup import atomic_write  # noqa: E402
from achlocalizer.core.kv import parse_kv_binary  # noqa: E402
from achlocalizer.core.schema import SteamSchema  # noqa: E402
from achlocalizer.formats import export_document  # noqa: E402
from achlocalizer.localization.project import LocalizationProject  # noqa: E402
from achlocalizer.steam.discovery import resolve_schema_path  # noqa: E402

SYNTHETIC_TRANSLATIONS = {
    "ACH_FIRST_STEP": {
        "title": "Первый шаг",
        "description": "Пройдите обучающую главу.",
    },
    "ACH_EMPTY_DESC": {
        "title": "Молчаливый наблюдатель",
        "description": "Теперь у достижения есть описание.",
    },
    "ACH_NO_RUSSIAN_YET": {
        "title": "За механическими вратами",
        "description": "Войдите во врата, которые открываются только в полночь.",
    },
    "ACH_JUNK_VALUE": {
        "title": "Слот с мусором",
        "description": "Найдите мусорное значение.",
    },
    "__group__/2": {
        "title": "Секреты",
        "description": "",
    },
    # ACH_ALCHEMIST keeps its existing Russian; ACH_LONG_TEXT keeps its long Russian;
    # ACH_LEGACY_NOTES is intentionally left untranslated to show the missing marker.
}

REAL_APP = "1448030"
REAL_TRANSLATIONS = {
    "THANK_YOU": ("Спасибо, что играли со мной", "Пройдите мою игру"),
    "TWO_LIVES": ("С вас достаточно испытаний", "Пройдите все испытания, имея только две жизни"),
    "MAKE_ME_DIZZY": ("Чего же вы пытаетесь добиться?", "Закружите меня до головокружения"),
    "QUITE_AN_ACHIEVEMENT": ("Это ещё какое достижение!", "Найдите то, что я вовсе не собирался прятать"),
    "JUGGLE_A_BALL": ("Вы знаете толк в спорте", "Подбрасывайте мяч 20 раз подряд"),
}

NIKO_APP = "925950"
NIKO_TRANSLATIONS = {
    "FROG_FAN": ("Фанат лягушек", "Потолкайте лягушек 1000 раз."),
    "LOST_AT_SEA": ("Потерялся в море", "Попробуйте покинуть остров."),
    "HOPELESS_ROMANTIC": ("Безнадёжный романтик", "Найдите всех лягушек-красавцев."),
    "EMLOYEE_OF_THE_MONTH": ("Сотрудник месяца!", "Соберите все монеты."),
    "BOTTLED_UP": ("Послание в бутылке", "Найдите все послания в бутылках."),
    "VOLLEY_DREAMS": ("Волейбольная мечта", "Наберите 10 очков в каждой волейбольной игре."),
    "SNAIL_FASHION_SHOW": ("Улиточный показ мод", "Соберите все наряды для улиток."),
}


def _portable(project: LocalizationProject) -> None:
    project.schema_path = ""
    if project.schema_filename:
        return


def build_synthetic(out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    demo = build_demo_schema()
    schema_path = os.path.join(out_dir, "UserGameStatsSchema_999001.bin")
    with open(schema_path, "wb") as fh:
        fh.write(demo)

    legacy = build_schema(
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
    with open(os.path.join(out_dir, "UserGameStatsSchema_999002.bin"), "wb") as fh:
        fh.write(legacy)

    project = LocalizationProject.from_schema_bytes(demo, path=schema_path)
    for key, values in SYNTHETIC_TRANSLATIONS.items():
        item = project.item_by_key(key)
        if item is None:
            raise SystemExit(f"demo schema lost item {key}")
        item.title.translation = values.get("title", "")
        if item.desc is not None:
            item.desc.translation = values.get("description", "")
    _portable(project)
    project.schema_filename = "UserGameStatsSchema_999001.bin"
    project_path = os.path.join(out_dir, "project_999001_ru.json")
    project.save(project_path)
    export_document(project, os.path.join(out_dir, "translation_999001_ru.csv"), layout="flat")
    export_document(project, os.path.join(out_dir, "translation_999001_ru_wide.csv"), layout="wide")
    export_document(project, os.path.join(out_dir, "translation_999001_ru.yaml"))
    result = project.build(demo)
    if not result.ok or result.data is None:
        raise SystemExit("synthetic example build failed: " + "; ".join(result.errors))
    atomic_write(os.path.join(out_dir, "UserGameStatsSchema_999001_ru.bin"), result.data)
    stats = project.stats()
    print(
        f"synthetic: {schema_path}; fields translated {stats['fields_translated'] + stats['fields_same_as_source']}"
        f" / {stats['fields_total']}, changed items {stats['items_changed']}, built size {len(result.data)} B"
    )


def build_real(out_dir: str, app_id: str) -> bool:
    try:
        schema_path = resolve_schema_path(app_id)
    except Exception as exc:  # noqa: BLE001
        print(f"real example skipped: {exc}")
        return False
    original = open(schema_path, "rb").read()
    schema = SteamSchema(parse_kv_binary(original), path=schema_path)
    if schema.app_id != app_id:
        print(f"real example skipped: schema app id {schema.app_id} != {app_id}")
        return False
    missing = [key for key in REAL_TRANSLATIONS if schema.find_item(key) is None]
    if missing:
        print(f"real example skipped: achievements not found in schema: {missing}")
        return False
    os.makedirs(out_dir, exist_ok=True)
    local_schema = os.path.join(out_dir, f"UserGameStatsSchema_{app_id}.bin")
    with open(local_schema, "wb") as fh:
        fh.write(original)
    project = LocalizationProject.from_schema_bytes(original, path=local_schema)
    for key, (title, desc) in REAL_TRANSLATIONS.items():
        item = project.item_by_key(key)
        item.title.translation = title
        item.desc.translation = desc
    _portable(project)
    project.schema_filename = f"UserGameStatsSchema_{app_id}.bin"
    project.save(os.path.join(out_dir, f"project_{app_id}_ru.json"))
    export_document(project, os.path.join(out_dir, f"translation_{app_id}_ru.csv"))
    result = project.build(original)
    if not result.ok or result.data is None:
        raise SystemExit("real example build failed: " + "; ".join(result.errors))
    atomic_write(os.path.join(out_dir, f"UserGameStatsSchema_{app_id}_ru.bin"), result.data)
    stats = project.stats()
    print(
        f"real {app_id} ({schema.gamename}): copied schema, project, CSV and built file; "
        f"translated fields {stats['fields_translated']} / {stats['fields_total']}, built size {len(result.data)} B"
    )
    return True


def build_real_niko(out_dir: str, app_id: str = NIKO_APP) -> bool:
    """Full Russian translation of Here Comes Niko! (7 achievements, 14 fields)."""
    try:
        schema_path = resolve_schema_path(app_id)
    except Exception as exc:  # noqa: BLE001
        print(f"Niko example skipped: {exc}")
        return False
    original = open(schema_path, "rb").read()
    schema = SteamSchema(parse_kv_binary(original), path=schema_path)
    if schema.app_id != app_id:
        print(f"Niko example skipped: schema app id {schema.app_id} != {app_id}")
        return False
    missing = [key for key in NIKO_TRANSLATIONS if schema.find_item(key) is None]
    if missing:
        print(f"Niko example skipped: achievements not found in schema: {missing}")
        return False
    os.makedirs(out_dir, exist_ok=True)
    local_schema = os.path.join(out_dir, f"UserGameStatsSchema_{app_id}.bin")
    with open(local_schema, "wb") as fh:
        fh.write(original)
    project = LocalizationProject.from_schema_bytes(original, path=local_schema)
    for key, (title, desc) in NIKO_TRANSLATIONS.items():
        item = project.item_by_key(key)
        item.title.translation = title
        item.desc.translation = desc
    _portable(project)
    project.schema_filename = f"UserGameStatsSchema_{app_id}.bin"
    project.save(os.path.join(out_dir, f"project_{app_id}_ru.json"))
    export_document(project, os.path.join(out_dir, f"translation_{app_id}_ru.csv"))
    export_document(project, os.path.join(out_dir, f"translation_{app_id}_ru.yaml"))
    result = project.build(original)
    if not result.ok or result.data is None:
        raise SystemExit("Niko example build failed: " + "; ".join(result.errors))
    atomic_write(os.path.join(out_dir, f"UserGameStatsSchema_{app_id}_ru.bin"), result.data)
    stats = project.stats()
    print(
        f"real {app_id} ({schema.gamename}): full translation, "
        f"translated fields {stats['fields_translated']} / {stats['fields_total']}, built size {len(result.data)} B"
    )
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--examples-dir", default=os.path.join(ROOT, "examples"))
    parser.add_argument("--real-app", default=REAL_APP, help="App ID для реального примера (по умолчанию 1448030)")
    parser.add_argument("--skip-real", action="store_true")
    args = parser.parse_args(argv)
    build_synthetic(os.path.join(args.examples_dir, "synthetic"))
    if not args.skip_real:
        build_real(os.path.join(args.examples_dir, "real", f"{args.real_app}_press_any_button"), args.real_app)
        build_real_niko(os.path.join(args.examples_dir, "real", f"{NIKO_APP}_here_comes_niko_ru"), NIKO_APP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
