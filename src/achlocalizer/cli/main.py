"""Command line interface: ``achloc`` (``python -m achlocalizer.cli``).

Every command supports ``--json`` for machine-readable output.  Exit code 0
means success, 1 means the operation failed (details are still printed), 2 is
reserved for command-line usage errors by argparse.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from typing import Any, Optional

from .. import __version__
from ..catalog import (
    CatalogClient,
    PROFILE_FORMAT,
    PROFILE_FORMAT_VERSION,
    build_from_translation,
    load_translation_file as load_catalog_translation,
    read_installed_profiles,
    record_installed_profile,
    translation_from_project,
    write_catalog_index,
    write_translation_file,
)
from ..core.backup import (
    BackupError,
    annotate_current_file_states,
    atomic_write,
    create_backup,
    default_backup_root,
    get_backup,
    install_schema,
    list_backups,
    restore_backup,
    sha256_bytes,
    sha256_file,
)
from ..core.processes import is_steam_running
from ..core.kv import KVParseError, parse_kv_binary
from ..core.languages import catalogue, language_label, normalize_language
from ..core.schema import (
    SteamSchema,
    apply_translations,
    diff_schemas,
    validate_bytes,
)
from ..formats import (
    TranslationFormatError,
    export_document,
    load_translation_file,
    yaml_available,
)
from ..formats.pofmt import (
    export_po_file,
    import_po_file,
    language_for_weblate_code,
    weblate_code_for_language,
)
from ..formats.weblate_api import WeblateError, weblate_pull, weblate_push
from ..localization.project import (
    FORMAT_NAME,
    LocalizationProject,
    item_internal_id,
)
from ..localization.library import LIBRARY_FORMAT, TranslationLibrary
from ..steam.autoinstall import auto_install, infer_steam_root
from ..steam.control import (
    launch_steam,
    restore_loginusers_backup,
    set_steam_offline_preference,
    shutdown_steam,
    wait_for_steam_started,
)
from ..steam.discovery import (
    SteamDiscovery,
    SteamNotFoundError,
    resolve_schema_path,
)
from ..steam.guard import (
    apply_stale_transfer,
    autostart_status,
    install_autostart,
    register_installed,
    remove_autostart,
    run_guard,
)

PROG = "achloc"
_SAFE_NAME_RE = re.compile(r"[^0-9A-Za-zА-Яа-яЁё._ -]+")


class CliError(RuntimeError):
    """User-facing error that should produce a clean message and exit code 1."""


# ======================================================================
# helpers
# ======================================================================
def _print_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _out(args: argparse.Namespace, payload: dict[str, Any], lines: Optional[list[str]] = None) -> int:
    payload.setdefault("ok", True)
    if getattr(args, "json", False):
        _print_json(payload)
    else:
        if lines:
            sys.stdout.write("\n".join(lines) + "\n")
        else:
            # Generic fallback: compact key/value summary
            for key, value in payload.items():
                if key in ("ok", "command"):
                    continue
                if isinstance(value, (list, dict)):
                    sys.stdout.write(f"{key}: {json.dumps(value, ensure_ascii=False)}\n")
                else:
                    sys.stdout.write(f"{key}: {value}\n")
    return 0 if payload.get("ok", True) else 1


def _fail(args: argparse.Namespace, command: str, message: str) -> int:
    if getattr(args, "json", False):
        _print_json({"ok": False, "command": command, "error": message})
    else:
        sys.stderr.write(f"Ошибка: {message}\n")
    return 1


def _read_bytes(path: str) -> bytes:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError as exc:
        raise CliError(f"Не удалось прочитать файл {path}: {exc}") from exc


def _read_json_file(path: str) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except OSError as exc:
        raise CliError(f"Не удалось прочитать файл {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CliError(f"Некорректный JSON в файле {path}: {exc}") from exc


def _load_project(path: str) -> LocalizationProject:
    if not os.path.isfile(path):
        raise CliError(f"Файл проекта не найден: {path}")
    data = _read_json_file(path)
    if not isinstance(data, dict):
        raise CliError("Файл проекта должен содержать JSON-объект")
    try:
        return LocalizationProject.from_dict(data)
    except ValueError as exc:
        raise CliError(f"Не удалось загрузить проект: {exc}") from exc


def _make_discovery(steam: Optional[str]) -> Optional[SteamDiscovery]:
    try:
        if steam:
            return SteamDiscovery([steam])
        return SteamDiscovery()
    except SteamNotFoundError:
        if steam:
            raise
        return None


def _resolve_original(
    project: LocalizationProject,
    project_path: Optional[str],
    original_arg: Optional[str],
    steam: Optional[str],
) -> tuple[str, bytes]:
    """Locate the original schema binary for a project."""
    if original_arg:
        expanded = os.path.abspath(os.path.expanduser(original_arg))
        if os.path.isfile(expanded):
            return expanded, _read_bytes(expanded)
        path = resolve_schema_path(original_arg, _make_discovery(steam))
        return path, _read_bytes(path)
    candidates: list[str] = []
    if project.schema_path:
        candidates.append(project.schema_path)
    if project_path:
        base = os.path.dirname(os.path.abspath(project_path))
        if project.schema_filename:
            candidates.append(os.path.join(base, project.schema_filename))
        if project.app_id:
            candidates.append(os.path.join(base, f"UserGameStatsSchema_{project.app_id}.bin"))
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.abspath(candidate), _read_bytes(candidate)
    discovery = _make_discovery(steam)
    if discovery is not None and project.app_id:
        game = discovery.find_game(project.app_id)
        if game is not None and game.schema_path and os.path.isfile(game.schema_path):
            return game.schema_path, _read_bytes(game.schema_path)
    raise CliError(
        "Не удалось найти исходную схему для проекта. Укажите --original путь_к_UserGameStatsSchema_<id>.bin "
        "или --steam путь_к_Steam (либо положите .bin рядом с файлом проекта)."
    )


def _schema_info_row(schema: SteamSchema, project: LocalizationProject) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in project.items:
        row: dict[str, Any] = {
            "key": item.key,
            "kind": item.kind,
            "api_name": item.api_name,
            "internal_id": item.internal_id,
            "title_original": item.title.original,
            "title_translation": item.title.translation,
            "title_status": item.title.status,
        }
        if item.desc is not None:
            row.update(
                {
                    "description_original": item.desc.original,
                    "description_translation": item.desc.translation,
                    "description_status": item.desc.status,
                }
            )
        rows.append(row)
    return rows


def _safe_filename(text: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", text).strip(" ._")
    return cleaned[:80] or "game"


# ======================================================================
# commands
# ======================================================================
def cmd_discover(args: argparse.Namespace) -> int:
    discovery = SteamDiscovery([args.steam] if args.steam else None)
    games = discovery.scan(include_without_schema=args.all)
    payload = {"ok": True, "command": "discover", **discovery.summary(), "games": [g.to_dict() for g in games]}
    lines = [
        "Корень Steam: " + (", ".join(discovery.steam_roots) or "—"),
        "Библиотеки: " + ", ".join(discovery.libraries),
        f"Папки со схемами: {', '.join(discovery.stats_dirs) or '—'}",
        f"Игр со схемами: {sum(1 for g in games if g.has_schema)}; "
        f"похоже, с достижениями: {sum(1 for g in games if g.has_schema and g.likely_has_achievements)}; "
        f"установлено без схемы: {sum(1 for g in games if not g.has_schema)}",
        "",
    ]
    for game in games:
        if game.has_schema:
            mark = "есть достижения" if game.likely_has_achievements else "нет достижений"
            if game.has_stats and not game.likely_has_achievements:
                mark = "схема без достижений"
            status = f"{mark}; {'установлена' if game.installed else 'не установлена'}"
            lines.append(f"{game.app_id:>8}  {game.name}  [{status}]  {game.schema_filename}")
        else:
            lines.append(f"{game.app_id:>8}  {game.name}  [установлена; схема достижений ещё не загружена Steam]")
    return _out(args, payload, lines)


def cmd_info(args: argparse.Namespace) -> int:
    discovery = _make_discovery(args.steam)
    path = resolve_schema_path(args.schema, discovery)
    data = _read_bytes(path)
    report = validate_bytes(data, path=path)
    if not report.get("ok"):
        payload = {"ok": False, "command": "info", "path": path, "errors": report.get("errors", [])}
        return _out(args, payload, ["Ошибка: " + "; ".join(report.get("errors", ["не удалось разобрать схему"]))])
    schema = SteamSchema(parse_kv_binary(data), path=path)
    project = LocalizationProject.from_schema(schema, raw_bytes=data)
    payload = {
        "ok": True,
        "command": "info",
        **schema.summary(),
        "sha256": report.get("sha256"),
        "lossless_roundtrip": report.get("lossless_roundtrip"),
        "stats": project.stats(),
    }
    if args.list:
        payload["items"] = _schema_info_row(schema, project)
    lines = [
        f"Файл: {path}",
        f"Игра: {schema.gamename or '(без названия)'} — App ID {schema.app_id}",
        f"Версия схемы: {schema.version}",
        f"Записей stats: {schema.stats_entries}; достижений: {len(schema.achievements)}; групп: {len(schema.groups)}",
        f"Языки в картах локализации ({len(schema.language_codes())}): {', '.join(schema.language_codes()) or '—'}",
        f"Русский присутствует: {'да' if 'russian' in [c.lower() for c in schema.language_codes()] else 'нет'}",
        f"SHA-256: {report.get('sha256')}",
        f"Побайтовая пересборка без изменений: {'да' if report.get('lossless_roundtrip') else 'НЕТ'}",
    ]
    non_utf8 = schema.non_utf8_strings()
    if non_utf8:
        lines.append(f"Строк не в UTF-8 (сохранены как есть): {len(non_utf8)}")
        for entry in non_utf8[:5]:
            lines.append(f"  {entry['path']} [{entry['encoding']}]: {entry['text']}")
    for warning in schema.warnings:
        lines.append("Предупреждение: " + warning)
    if args.list:
        lines.append("")
        for item in payload.get("items", []):
            lines.append(
                f"[{item['key']}] {item['title_original']} / перевод: {item['title_translation'] or '—'}"
            )
            if "description_original" in item:
                lines.append(
                    f"    {item['description_original']} / перевод: {item['description_translation'] or '—'}"
                )
    return _out(args, payload, lines)


def cmd_validate(args: argparse.Namespace) -> int:
    path = os.path.abspath(args.path)
    if not os.path.isfile(path):
        return _fail(args, "validate", f"Файл не найден: {path}")
    report = validate_bytes(_read_bytes(path), path=path)
    payload = {"command": "validate", **report}
    lines = [
        f"Файл: {path}",
        f"Результат: {'корректен' if report.get('ok') else 'ОШИБКА'}",
        f"Игра: {report.get('gamename', '')} (App ID {report.get('app_id', '')})",
        f"Достижений: {report.get('achievements')}; языков: {len(report.get('languages', []))}",
        f"Побайтовая пересборка: {'совпадает' if report.get('lossless_roundtrip') else 'не проверена/не совпадает'}",
    ]
    for warning in report.get("warnings", []):
        lines.append("Предупреждение: " + warning)
    for error in report.get("errors", []):
        lines.append("Ошибка: " + error)
    return _out(args, payload, lines)


def _extract_project(args: argparse.Namespace, target: str) -> tuple[LocalizationProject, str]:
    discovery = _make_discovery(getattr(args, "steam", None))
    path = resolve_schema_path(target, discovery)
    data = _read_bytes(path)
    try:
        project = LocalizationProject.from_schema_bytes(
            data,
            source_language=args.source_language,
            target_language=args.target_language,
            path=path,
        )
    except KVParseError as exc:
        raise CliError(f"Файл {path} не является корректной бинарной схемой: {exc}") from exc
    return project, path


def cmd_extract(args: argparse.Namespace) -> int:
    project, path = _extract_project(args, args.schema)
    output = os.path.abspath(args.output)
    fmt = "json"
    if args.format != "auto":
        fmt = args.format
    elif os.path.splitext(output)[1].lower() in (".csv", ".tsv", ".json", ".yaml", ".yml"):
        fmt = {".csv": "csv", ".tsv": "csv", ".json": "json", ".yaml": "yaml", ".yml": "yaml"}[
            os.path.splitext(output)[1].lower()
        ]
    if fmt == "csv":
        from ..formats import export_csv_flat, export_csv_wide

        if args.layout == "wide":
            export_csv_wide(project, output)
        else:
            export_csv_flat(project, output)
        used = "csv-" + args.layout
    elif fmt == "yaml":
        from ..formats import export_yaml

        export_yaml(project, output)
        used = "yaml"
    else:
        project.save(output)
        used = "json"
    stats = project.stats()
    payload = {
        "ok": True,
        "command": "extract",
        "schema": path,
        "output": output,
        "format": used,
        "app_id": project.app_id,
        "gamename": project.gamename,
        "source_language": project.source_language,
        "target_language": project.target_language,
        "stats": stats,
    }
    lines = [
        f"Схема: {path}",
        f"Игра: {project.gamename or '(без названия)'} (App ID {project.app_id})",
        f"Экспортировано в {output} ({used})",
        f"Достижений: {stats['achievements']}; групп: {stats['groups']}; полей: {stats['fields_total']}",
        f"Переведено: {stats['fields_translated']}; уже было в схеме: {stats['fields_translated'] + stats['fields_same_as_source']}; "
        f"не переведено: {stats['fields_untranslated']}; legacy: {stats['fields_unsupported']}",
    ]
    return _out(args, payload, lines)


def cmd_export(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    output = os.path.abspath(args.output)
    used = export_document(project, output, fmt=args.format, layout=args.layout)
    stats = project.stats()
    payload = {
        "ok": True,
        "command": "export",
        "project": os.path.abspath(args.project),
        "output": output,
        "format": used,
        "layout": args.layout if used == "csv" else None,
        "stats": stats,
    }
    lines = [f"Экспортировано в {output} ({used})", f"Полей: {stats['fields_total']}; переведено: {stats['fields_translated']}"]
    return _out(args, payload, lines)


def cmd_import(args: argparse.Namespace) -> int:
    project_path = args.project
    project = _load_project(project_path)
    report = project.import_file(
        args.file,
        fmt=args.format,
        allow_language_mismatch=args.force_language,
        dry_run=args.dry_run,
    )
    saved = False
    if report.ok and not args.dry_run:
        project.save(project_path)
        saved = True
    payload = {
        "ok": report.ok,
        "command": "import",
        "project": os.path.abspath(project_path),
        "file": os.path.abspath(args.file),
        "dry_run": bool(args.dry_run),
        "saved": saved,
        "report": report.to_dict(),
        "stats": project.stats(),
    }
    r = report.to_dict()
    lines = [
        f"Импорт {args.file} → {project_path}" + (" (пробный прогон, без сохранения)" if args.dry_run else ""),
        f"Формат: {r['format']} ({r['encoding'] or '—'}); строк: {r['rows']}; полей в файле: {r['edits']}",
        f"Применено: {r['applied']}; без изменений: {r['unchanged']}; пустых (не перезаписывают): {r['skipped_empty']}; "
        f"отсутствующих: {r['skipped_missing']}; неподдерживаемых (legacy): {r['skipped_unsupported']}",
        f"Дубликаты (одинаковые): {r['duplicates_identical']}; конфликты: {len(r['conflicts'])}; "
        f"неизвестные ID: {len(r['unknown'])}; несовпадения оригинала: {len(r['original_mismatches'])}",
    ]
    for err in r["errors"]:
        lines.append("Ошибка: " + err)
    for w in r["warnings"][:20]:
        lines.append("Предупреждение: " + w)
    for u in r["unknown"][:10]:
        lines.append(f"  неизвестный ID (строка {u['row']}): {u['key'] or u['api_name'] or u['internal_id']} [{u['reason']}]")
    for c in r["conflicts"][:10]:
        lines.append(f"  конфликт (строка {c['row']}): {c['key']}/{c['field']} — оставлено {c['kept']!r}, проигнорировано {c['ignored']!r}")
    if saved:
        lines.append("Проект сохранён.")
    return _out(args, payload, lines)


def _verify_written_file(path: str, expected: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {"path": path, "bytes_equal": False, "sha256": "", "parses": False, "achievements": None}
    try:
        with open(path, "rb") as fh:
            actual = fh.read()
    except OSError as exc:
        result["error"] = str(exc)
        return result
    result["sha256"] = sha256_bytes(actual)
    result["bytes_equal"] = actual == expected
    try:
        schema = SteamSchema(parse_kv_binary(actual), path=path)
        result["parses"] = True
        result["achievements"] = len(schema.achievements)
        result["app_id"] = schema.app_id
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
    return result


def _write_built_output(
    args: argparse.Namespace,
    project: LocalizationProject,
    original_path: str,
    original_bytes: bytes,
    output: str,
) -> tuple[int, dict[str, Any]]:
    """Shared implementation of ``build`` / ``apply``: never overwrites the original."""
    output = os.path.abspath(output)
    if os.path.normcase(output) == os.path.normcase(os.path.abspath(original_path)):
        raise CliError(
            "Нельзя записывать результат поверх исходной схемы: для установки в Steam "
            "с резервной копией и проверкой используйте 'install' (или 'apply --install'), "
            "а для build/apply укажите другой путь в -o."
        )
    result, report = project.build_with_report(original_bytes, allow_legacy_conversion=args.convert_legacy)
    payload: dict[str, Any] = {"command": args.command, "ok": False, "project": None}
    if not result.ok or result.data is None:
        payload["report"] = report
        return 1, payload
    atomic_write(output, result.data)
    verification = _verify_written_file(output, result.data)
    verified = bool(verification.get("bytes_equal") and verification.get("parses"))
    payload.update(
        {
            "ok": verified,
            "original": original_path,
            "output": output,
            "size": len(result.data),
            "identical_to_original": result.identical_to_original,
            "output_verification": verification,
            "report": report,
        }
    )
    if not verified:
        payload["report"].setdefault("errors", []).append("Записанный файл не прошёл проверку перечитыванием")
        payload["ok"] = False
    return (0 if payload["ok"] else 1), payload


def _format_build_lines(payload: dict[str, Any]) -> list[str]:
    report = payload.get("report", {})
    lines = []
    if payload.get("output"):
        lines.append(f"Собранный файл: {payload['output']} ({payload.get('size')} байт)")
    lines.append(
        f"App ID {report.get('app_id')}; язык перевода: {language_label(report.get('target_language', ''))}; "
        f"изменено: {report.get('changed')} (добавлено: {report.get('added')}, обновлено: {report.get('updated')}); "
        f"без изменений: {report.get('unchanged')}; legacy пропущено: {report.get('skipped_legacy')}"
    )
    v = report.get("verification", {})
    lines.append(
        f"Проверка: {'OK' if v.get('ok') else 'ОШИБКА'}; подтверждено изменений: {v.get('verified_changes')} из {v.get('expected_changes')}; "
        f"неожиданных изменений: {sum(1 for d in v.get('diffs', []) if d.get('kind')) - v.get('verified_changes', 0)}"
    )
    if payload.get("output_verification"):
        ov = payload["output_verification"]
        lines.append(
            f"Перечитывание записанного файла: {'совпадает побайтово, разбирается' if ov.get('bytes_equal') and ov.get('parses') else 'ОШИБКА'}"
        )
    for err in report.get("errors", []):
        lines.append("Ошибка: " + err)
    for warning in report.get("warnings", []):
        lines.append("Предупреждение: " + warning)
    return lines


def cmd_build(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    original_path, original_bytes = _resolve_original(project, args.project, args.original, args.steam)
    code, payload = _write_built_output(args, project, original_path, original_bytes, args.output)
    payload["project"] = os.path.abspath(args.project)
    return _out(args, payload, _format_build_lines(payload))


def cmd_apply(args: argparse.Namespace) -> int:
    if not args.output and not args.install:
        raise CliError("Укажите -o файл (собрать в отдельный .bin) или --install (установить в Steam с резервной копией)")
    if args.output and args.install:
        raise CliError("Нельзя одновременно указывать -o и --install")
    discovery = _make_discovery(args.steam)
    schema_path = resolve_schema_path(args.schema, discovery)
    original_bytes = _read_bytes(schema_path)
    try:
        project = LocalizationProject.from_schema_bytes(
            original_bytes,
            source_language=args.source_language,
            target_language=args.target_language,
            path=schema_path,
        )
    except KVParseError as exc:
        raise CliError(f"Файл {schema_path} не является корректной бинарной схемой: {exc}") from exc
    payload_t = load_translation_file(
        args.translations,
        fmt=args.format,
        target_language=project.target_language,
        source_language=project.source_language,
    )
    report = project.merge_payload(payload_t, source=os.path.abspath(args.translations))
    if not report.ok:
        payload = {
            "ok": False,
            "command": "apply",
            "schema": schema_path,
            "translations": os.path.abspath(args.translations),
            "import_report": report.to_dict(),
        }
        lines = ["Импорт перевода не выполнен:"] + ["Ошибка: " + e for e in report.errors]
        return _out(args, payload, lines)
    if args.output:
        code, payload = _write_built_output(args, project, schema_path, original_bytes, args.output)
        payload["import_report"] = report.to_dict()
        lines = _format_import_summary(report) + [""] + _format_build_lines(payload)
        return _out(args, payload, lines)
    # --install
    result, build_report = project.build_with_report(original_bytes, allow_legacy_conversion=args.convert_legacy)
    payload = {
        "ok": False,
        "command": "apply",
        "schema": schema_path,
        "translations": os.path.abspath(args.translations),
        "import_report": report.to_dict(),
        "build_report": build_report,
        "install": None,
    }
    lines = _format_import_summary(report) + [""] + _format_build_lines({"report": build_report})
    if not result.ok or result.data is None:
        return _out(args, payload, lines)
    install_report = install_schema(result.data, schema_path, project.app_id, args.backup_dir)
    payload["install"] = install_report
    payload["ok"] = bool(install_report.get("ok"))
    lines.extend(_format_install_lines(install_report))
    if payload["ok"]:
        payload["registered"] = _register_for_guard(project.app_id, result.data, schema_path, args.translations, original_bytes=original_bytes, target_language=project.target_language, source_language=project.source_language)
        lines.append("Перевод зарегистрирован в хранителе (будет восстанавливаться при перезаписи; см. achloc guard).")
    return _out(args, payload, lines)


def _format_import_summary(report: Any) -> list[str]:
    r = report.to_dict()
    return [
        f"Импорт перевода: применено {r['applied']}, без изменений {r['unchanged']}, пустых {r['skipped_empty']}, "
        f"неизвестных {len(r['unknown'])}, конфликтов {len(r['conflicts'])}, дубликатов {r['duplicates_identical']}"
    ]


def _format_install_lines(install_report: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if install_report.get("ok"):
        lines.append(f"Установлено в {install_report.get('target_path')}")
        lines.append(f"SHA-256 установленного файла: {install_report.get('installed_sha256')}")
        backup = install_report.get("backup") or {}
        if backup:
            lines.append(f"Резервная копия: {backup.get('backup_id')} → {backup.get('backup_path')}")
        lines.append("Проверка перечитыванием: OK")
    else:
        lines.append("Установка НЕ выполнена:")
        for err in install_report.get("errors", []):
            lines.append("Ошибка: " + err)
    for warning in install_report.get("warnings", []):
        lines.append("Предупреждение: " + warning)
    return lines


def cmd_install(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    original_path, original_bytes = _resolve_original(project, args.project, args.original, args.steam)
    result, report = project.build_with_report(original_bytes, allow_legacy_conversion=args.convert_legacy)
    payload: dict[str, Any] = {
        "ok": False,
        "command": "install",
        "project": os.path.abspath(args.project),
        "original": original_path,
        "build": report,
        "install": None,
    }
    lines = _format_build_lines({"report": report}) + [""]
    if not result.ok or result.data is None:
        return _out(args, payload, lines)
    install_report = install_schema(result.data, original_path, project.app_id, args.backup_dir)
    payload["install"] = install_report
    payload["ok"] = bool(install_report.get("ok"))
    lines.extend(_format_install_lines(install_report))
    if payload["ok"]:
        payload["registered"] = _register_for_guard(project.app_id, result.data, original_path, args.project, original_bytes=original_bytes, target_language=project.target_language, source_language=project.source_language)
        lines.append("Перевод зарегистрирован в хранителе (будет восстанавливаться при перезаписи; см. achloc guard).")
    return _out(args, payload, lines)


def _format_auto_install_lines(report: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for step in report.get("steps", []):
        lines.append("• " + step)
    if report.get("ok"):
        state = report.get("final_state", "")
        if state == "installed":
            lines.append("Автоустановка завершена: перевод установлен, файл схемы не затёрт Steam.")
    else:
        lines.append("Автоустановка НЕ завершена:")
    for error in report.get("errors", []):
        lines.append("Ошибка: " + error)
    for warning in report.get("warnings", []):
        lines.append("Предупреждение: " + warning)
    return lines


def cmd_auto_install(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    original_path, original_bytes = _resolve_original(project, args.project, args.original, args.steam)
    result, report = project.build_with_report(original_bytes, allow_legacy_conversion=args.convert_legacy)
    payload: dict[str, Any] = {
        "ok": False,
        "command": "auto-install",
        "project": os.path.abspath(args.project),
        "original": original_path,
        "build": report,
        "auto": None,
    }
    lines = _format_build_lines({"report": report}) + [""]
    if not result.ok or result.data is None:
        return _out(args, payload, lines)
    steam_root = os.path.abspath(args.steam) if args.steam else None
    if steam_root is None:
        try:
            discovery = _make_discovery(None)
            steam_root = discovery.primary_root if discovery is not None else None
        except Exception:  # noqa: BLE001 - root is also inferred from the target path
            steam_root = None
    auto_report = auto_install(
        result.data,
        original_path,
        project.app_id,
        backup_root=args.backup_dir,
        steam_root=steam_root,
        relaunch=not args.no_relaunch,
        offline=bool(getattr(args, "offline", False)),
        account=getattr(args, "account", None),
        guard_seconds=args.guard_seconds,
        shutdown_timeout=args.shutdown_timeout,
        launch_timeout=args.launch_timeout,
        reapply_attempts=args.reapply_attempts,
    )
    payload["auto"] = auto_report
    payload["ok"] = bool(auto_report.get("ok"))
    lines.extend(_format_auto_install_lines(auto_report))
    if payload["ok"]:
        payload["registered"] = _register_for_guard(project.app_id, result.data, original_path, args.project, original_bytes=original_bytes, target_language=project.target_language, source_language=project.source_language)
        lines.append(
            "Перевод зарегистрирован в хранителе (хранитель восстанавливает перевод при перезаписи; "
            "форсированный автономный режим — опция --force-offline, см. achloc guard)."
        )
    return _out(args, payload, lines)


def cmd_weblate_pull(args: argparse.Namespace) -> int:
    url = args.url or os.environ.get("WEBLATE_URL") or ""
    text = weblate_pull(url, args.project_slug, args.component_slug, args.lang, token=None)
    out = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    payload = {"ok": True, "command": "weblate-pull", "output": out, "language": args.lang, "bytes": len(text.encode("utf-8"))}
    return _out(args, payload, [f"PO скачан из Weblate: {out} ({payload['bytes']} байт)"])


def cmd_weblate_push(args: argparse.Namespace) -> int:
    url = args.url or os.environ.get("WEBLATE_URL") or ""
    text = open(args.po_file, "r", encoding="utf-8-sig").read()
    result = weblate_push(
        url,
        args.project_slug,
        args.component_slug,
        args.lang,
        text,
        token=None,
        filename=os.path.basename(args.po_file),
        method=args.upload_method,
    )
    payload = {"ok": True, "command": "weblate-push", "language": args.lang, "result": result}
    return _out(args, payload, [f"PO загружен в Weblate (метод {args.upload_method}); HTTP {result.get('status')}"])


def cmd_weblate_export(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    stats = export_po_file(project, args.output, weblate_language=args.weblate_language)
    payload = {"ok": True, "command": "weblate-export", "project": os.path.abspath(args.project), **stats}
    lines = [
        f"PO для Weblate сохранён: {stats['path']}",
        f"  Игра: {project.gamename} (App ID {project.app_id})",
        f"  Языки: {project.source_language} → {project.target_language} (Weblate: {stats['weblate_language']})",
        f"  Строк: {stats['entries']}; пропущено пустых исходников: {stats['skipped_empty_source']}; legacy: {stats['skipped_legacy']}",
    ]
    return _out(args, payload, lines)


def cmd_weblate_import(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    report = import_po_file(project, args.po_file, dry_run=args.dry_run, force_language=args.force_language)
    if report.ok and not args.dry_run and report.applied > 0:
        project.save(args.project)
    payload = {
        "ok": bool(report.ok),
        "command": "weblate-import",
        "project": os.path.abspath(args.project),
        "file": os.path.abspath(args.po_file),
        "dry_run": bool(args.dry_run),
        "report": report.to_dict(),
    }
    lines = [
        f"Импорт PO {'(dry-run) ' if args.dry_run else ''}: {'OK' if report.ok else 'ошибка'}",
        f"  Строк: {report.rows_total}; применено: {report.applied}; без изменений: {report.unchanged}; "
        f"пустых: {report.skipped_empty}; неизвестных ID: {len(report.unknown)}; "
        f"расхождений исходника: {len(report.original_mismatches)}",
    ]
    for warning in report.warnings:
        lines.append("Предупреждение: " + warning)
    for error in report.errors:
        lines.append("Ошибка: " + error)
    return _out(args, payload, lines)


def _format_catalog_install_lines(payload: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    translation = payload.get("translation") or {}
    lines.append(
        f"Перевод: {translation.get('game')} (App ID {translation.get('app_id')}), язык {translation.get('language')}, "
        f"версия {translation.get('version')}; источник: {payload.get('source')}"
    )
    build = payload.get("build") or {}
    lines.append(
        f"Сборка из локальной схемы: {'OK' if build.get('ok') else 'ОШИБКА'}; изменено полей: {build.get('changed', 0)}"
    )
    for warning in build.get("warnings", []):
        lines.append("Предупреждение: " + str(warning))
    for error in build.get("errors", []):
        lines.append("Ошибка: " + str(error))
    if payload.get("output"):
        lines.append(f"Собранный файл: {payload['output']}")
    auto = payload.get("auto")
    if auto:
        lines.extend(_format_auto_install_lines(auto))
    registered = payload.get("registered")
    if registered:
        lines.append(f"Перевод зарегистрирован в хранителе (SHA-256 {str(registered.get('sha256', ''))[:12]}…).")
    autostart = payload.get("guard_autostart")
    if autostart:
        if autostart.get("ok"):
            lines.append("Хранитель добавлен в автозапуск Windows.")
        else:
            lines.append("Не удалось добавить хранитель в автозапуск: " + str(autostart.get("error") or "неизвестная ошибка"))
    return lines


def cmd_catalog_bundle(args: argparse.Namespace) -> int:
    project = _load_project(args.project)
    try:
        translation = translation_from_project(
            project,
            profile_id=args.profile,
            team=args.team,
            version=args.version,
            license=args.license or "",
            authors=args.author or [],
            updated_at=args.updated_at,
            game=args.game,
            description=args.description or "",
        )
    except ValueError as exc:
        return _fail(args, "catalog-bundle", str(exc))
    out_dir = os.path.abspath(args.out or "catalog")
    team_dir = os.path.join(out_dir, "teams", translation["profile_id"])
    os.makedirs(team_dir, exist_ok=True)
    profile_path = os.path.join(team_dir, "profile.json")
    if not os.path.exists(profile_path):
        profile_data = {
            "format": PROFILE_FORMAT,
            "format_version": PROFILE_FORMAT_VERSION,
            "id": translation["profile_id"],
            "team": translation["team"],
            "language": translation["language"],
            "created_at": translation.get("updated_at") or translation.get("updated_at", ""),
            "description": translation.get("description", ""),
            "license": translation.get("license", ""),
            "rules_url": "",
            "glossary_url": "",
        }
        atomic_write(profile_path, (json.dumps(profile_data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    rel_path = os.path.join("teams", translation["profile_id"], "games", f"{translation['app_id']}.json")
    path = os.path.join(out_dir, rel_path)
    write_translation_file(path, translation)
    fields = sum(len(v) for v in translation["entries"].values())
    payload = {
        "ok": True,
        "command": "catalog-bundle",
        "path": path,
        "app_id": translation["app_id"],
        "game": translation["game"],
        "language": translation["language"],
        "version": translation["version"],
        "achievements": len(translation["entries"]),
        "fields": fields,
        "sha256": sha256_bytes(open(path, "rb").read()),
    }
    lines = [
        f"Перевод для каталога сохранён: {path}",
        f"  {translation['game']} (App ID {translation['app_id']}), язык {translation['language']}, "
        f"достижений: {len(translation['entries'])}, полей: {fields}",
    ]
    return _out(args, payload, lines)


def cmd_catalog_index(args: argparse.Namespace) -> int:
    root = os.path.abspath(args.catalog_dir)
    output = os.path.abspath(args.output) if args.output else os.path.join(root, "index.json")
    index = write_catalog_index(root, output_path=output, base_url=args.base_url or "", generated_at=args.generated_at)
    payload = {
        "ok": True,
        "command": "catalog-index",
        "catalog": root,
        "output": output,
        "entries": len(index["entries"]),
        "index": index,
    }
    lines = [
        f"Индекс каталога собран: {output}",
        f"Записей: {len(index['entries'])}",
    ]
    for entry in index["entries"]:
        lines.append(
            f"  {entry['app_id']}  {entry['game']}  [{entry['language']}]  v{entry['version']}  "
            f"достижений: {entry['achievements']}  sha256: {entry['sha256'][:12]}…"
        )
    return _out(args, payload, lines)


def _select_catalog_entry(entries: list[dict[str, Any]]) -> dict[str, Any]:
    def sort_key(entry: dict[str, Any]) -> tuple[str, str]:
        return (str(entry.get("updated_at") or ""), str(entry.get("version") or ""))

    return sorted(entries, key=sort_key)[-1]


def cmd_catalog_install(args: argparse.Namespace) -> int:
    app_id = (args.app_id or "").strip()
    translation = None
    source_label = ""
    entry = None
    if args.translation_file:
        translation = load_catalog_translation(args.translation_file)
        source_label = os.path.abspath(args.translation_file)
        if app_id and app_id != translation["app_id"]:
            raise CliError(
                f"App ID ({app_id}) не совпадает с App ID в файле перевода ({translation['app_id']})"
            )
        app_id = translation["app_id"]
        if args.lang:
            expected = normalize_language(args.lang)
            if expected and expected != translation["language"]:
                raise CliError(
                    f"Язык перевода в файле ({translation['language']}) не совпадает с --lang {args.lang}"
                )
    else:
        if not app_id:
            raise CliError("Укажите App ID или --translation-file путь_к_переводу.json")
        client = CatalogClient(args.catalog_url, cache_dir=args.cache_dir)
        wanted_lang = args.lang or "russian"
        entries = client.find(app_id, language=wanted_lang)
        if not entries:
            other = client.find(app_id)
            if other:
                available = ", ".join(sorted({str(e.get("language")) for e in other}))
                raise CliError(f"Для App ID {app_id} нет перевода на языке {wanted_lang}; доступны: {available}")
            raise CliError(f"В каталоге нет перевода для App ID {app_id}")
        if args.profile and not any(str(e.get("profile_id")) == args.profile for e in entries):
            available = ", ".join(sorted({str(e.get("profile_id")) for e in entries}))
            raise CliError(f"В каталоге нет профиля {args.profile} для App ID {app_id}; доступны: {available}")
        installed = read_installed_profiles()
        installed_pid = ""
        info = installed.get(str(app_id))
        if isinstance(info, dict):
            installed_pid = str(info.get("profile_id") or "")
        entry = client.select_entry(
            app_id, wanted_lang,
            app_choice=args.profile or "",
            installed_profile=installed_pid,
        )
        if entry is None:
            raise CliError(f"В каталоге нет перевода для App ID {app_id}")
        translation = client.get_translation(entry, refresh=bool(args.refresh))
        source_label = client.translation_url(entry)

    discovery = _make_discovery(args.steam)
    if args.original:
        original_path = resolve_schema_path(args.original, discovery)
    else:
        original_path = resolve_schema_path(app_id, discovery)
    original_bytes = _read_bytes(original_path)
    result = build_from_translation(
        translation, original_bytes, allow_legacy_conversion=args.convert_legacy
    )
    report = result.to_dict()
    warnings = list(report.get("warnings") or [])
    schema_sha = sha256_bytes(original_bytes)
    known_hashes = translation.get("schema_sha256") or []
    if known_hashes and schema_sha not in known_hashes:
        warnings.append(
            "Схема игры отличается от версии, для которой собран перевод (возможно, игра обновлялась). "
            "Перевод применён по стабильным ID; новые или изменённые строки остались на исходном языке."
        )
    report["warnings"] = warnings
    translation_meta = {
        "app_id": translation["app_id"],
        "game": translation["game"],
        "language": translation["language"],
        "profile_id": translation.get("profile_id", ""),
        "team": translation.get("team", ""),
        "source_language": translation["source_language"],
        "version": translation["version"],
        "updated_at": translation.get("updated_at", ""),
        "authors": translation.get("authors", []),
        "license": translation.get("license", ""),
        "entries": len(translation["entries"]),
        "sha256": entry.get("sha256") if entry else sha256_bytes(
            json.dumps(translation, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ),
    }
    payload: dict[str, Any] = {
        "ok": False,
        "command": "catalog-install",
        "app_id": app_id,
        "translation": translation_meta,
        "source": source_label,
        "original": original_path,
        "build": report,
        "output": None,
        "auto": None,
        "registered": None,
        "guard_autostart": None,
    }
    if not result.ok or result.data is None:
        payload["ok"] = False
        lines = _format_catalog_install_lines(payload)
        return _finish_catalog_install(args, payload, lines)

    if args.output:
        out_path = os.path.abspath(args.output)
        if os.path.normcase(out_path) == os.path.normcase(os.path.abspath(original_path)):
            raise CliError("Нельзя записать собранный файл поверх исходной схемы; используйте установку без --output")
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        atomic_write(out_path, result.data)
        payload["ok"] = True
        payload["output"] = out_path
        return _finish_catalog_install(args, payload, _format_catalog_install_lines(payload))

    steam_root = os.path.abspath(args.steam) if args.steam else None
    if steam_root is None:
        steam_root = infer_steam_root(original_path)
    auto_report = auto_install(
        result.data,
        original_path,
        app_id,
        backup_root=args.backup_dir,
        steam_root=steam_root,
        relaunch=not args.no_relaunch,
        offline=bool(args.offline),
        account=getattr(args, "account", None),
        guard_seconds=args.guard_seconds,
        shutdown_timeout=args.shutdown_timeout,
        launch_timeout=args.launch_timeout,
        reapply_attempts=args.reapply_attempts,
        progress=None if args.quiet else (lambda message: None),
    )
    payload["auto"] = auto_report
    payload["ok"] = bool(auto_report.get("ok"))
    if payload["ok"]:
        payload["registered"] = _register_for_guard(app_id, result.data, original_path, source_label, original_bytes=original_bytes, target_language=translation.get("language"), source_language=translation.get("source_language", "english"))
        try:
            record_installed_profile(
                app_id,
                str(translation.get("profile_id") or entry.get("profile_id") if entry else translation.get("profile_id") or ""),
                team=str(translation.get("team") or ""),
                applied_schema_sha256=sha256_bytes(result.data),
                original_schema_sha256=sha256_bytes(original_bytes),
            )
        except OSError:
            pass
        if args.guard_autostart:
            res = install_autostart(force_offline=bool(args.guard_force_offline))
            payload["guard_autostart"] = res
            if not res.get("ok"):
                payload["auto"].setdefault("warnings", []).append(
                    "Не удалось добавить хранитель в автозапуск: " + str(res.get("error") or "неизвестная ошибка")
                )
    lines = _format_catalog_install_lines(payload)
    return _finish_catalog_install(args, payload, lines)


def _finish_catalog_install(args: argparse.Namespace, payload: dict[str, Any], lines: list[str]) -> int:
    if getattr(args, "json", False):
        _print_json(payload)
        return 0 if payload.get("ok") else 1
    if getattr(args, "quiet", False):
        if not payload.get("ok"):
            for line in lines:
                if line.startswith("Ошибка") or line.startswith("Установка НЕ выполнена"):
                    sys.stderr.write(line + "\n")
        return 0 if payload.get("ok") else 1
    if lines:
        sys.stdout.write("\n".join(lines) + "\n")
    return 0 if payload.get("ok") else 1


def _register_for_guard(
    app_id: str,
    built_bytes: bytes,
    target_path: str,
    source: str = "",
    *,
    original_bytes: Optional[bytes] = None,
    target_language: Optional[str] = None,
    source_language: str = "english",
) -> Optional[dict[str, Any]]:
    """Store the installed translation and baseline for the guard; never fail the main command."""
    try:
        return register_installed(
            app_id,
            built_bytes,
            target_path,
            source=source,
            original_bytes=original_bytes,
            target_language=target_language,
            source_language=source_language,
        )
    except (OSError, ValueError):
        return None


def cmd_catalog_sync(args: argparse.Namespace) -> int:
    """Install/update all catalog translations for installed Steam games at once."""
    client = CatalogClient(args.catalog_url, cache_dir=args.cache_dir)
    index = client.index(refresh=bool(args.refresh))
    wanted_lang = normalize_language(args.lang or "russian")
    only_ids = {x.strip() for x in (args.app_ids or "").split(",") if x.strip()}
    entries_by_app: dict[str, list[dict[str, Any]]] = {}
    for entry in index.get("entries", []):
        if normalize_language(str(entry.get("language") or "")) != wanted_lang:
            continue
        app_id = str(entry.get("app_id") or "")
        if only_ids and app_id not in only_ids:
            continue
        entries_by_app.setdefault(app_id, []).append(entry)

    payload: dict[str, Any] = {
        "ok": False,
        "command": "catalog-sync",
        "language": wanted_lang,
        "catalog_url": args.catalog_url or client.index_url,
        "dry_run": bool(args.dry_run),
        "results": [],
        "errors": [],
        "warnings": [],
        "steam_closed": None,
        "offline_preference": None,
        "relaunch": False,
        "launch": None,
        "registered": [],
        "guard_autostart": None,
    }
    lines: list[str] = []
    if not entries_by_app:
        payload["errors"].append(f"В каталоге нет переводов на языке {wanted_lang}")
        return _finish_catalog_sync(args, payload, lines)

    discovery = _make_discovery(args.steam)
    installed_manifest = read_installed_profiles()
    tasks: list[dict[str, Any]] = []
    for app_id in sorted(entries_by_app):
        app_entries = entries_by_app[app_id]
        if args.profile:
            app_entries = [e for e in app_entries if str(e.get("profile_id")) == args.profile]
            if not app_entries:
                continue
        installed_info = installed_manifest.get(str(app_id))
        installed_pid = str(installed_info.get("profile_id") or "") if isinstance(installed_info, dict) else ""
        entry = client.select_entry(
            app_id, wanted_lang,
            app_choice=args.profile or "",
            installed_profile=installed_pid,
        )
        if entry is None:
            continue
        record: dict[str, Any] = {
            "app_id": app_id,
            "game": entry.get("game", ""),
            "language": wanted_lang,
            "profile_id": str(entry.get("profile_id") or ""),
            "team": str(entry.get("team") or ""),
            "status": "pending",
            "ok": False,
            "path": "",
            "changed": 0,
            "already_installed": False,
            "backup_id": "",
            "warnings": [],
            "errors": [],
        }
        payload["results"].append(record)
        try:
            original_path = resolve_schema_path(app_id, discovery)
        except (FileNotFoundError, ValueError) as exc:
            record["status"] = "skipped"
            record["errors"].append(str(exc))
            payload["warnings"].append(f"App ID {app_id}: {exc}")
            continue
        record["path"] = original_path
        try:
            translation = client.get_translation(entry, refresh=bool(args.refresh))
            original_bytes = _read_bytes(original_path)
            build = build_from_translation(
                translation, original_bytes, allow_legacy_conversion=bool(args.convert_legacy)
            )
        except (ValueError, OSError) as exc:
            record["status"] = "error"
            record["errors"].append(str(exc))
            payload["errors"].append(f"App ID {app_id}: {exc}")
            continue
        record["changed"] = len([c for c in build.changes if c.action not in ("unchanged", "skipped_legacy")])
        record["warnings"] = list(build.warnings)
        if not build.ok or build.data is None:
            record["status"] = "error"
            record["errors"].extend(build.errors or ["ошибка сборки"])
            payload["errors"].append(f"App ID {app_id}: " + "; ".join(build.errors or ["ошибка сборки"]))
            continue
        record["already_installed"] = sha256_bytes(build.data) == sha256_bytes(original_bytes)
        record["_data"] = build.data
        record["_original"] = original_bytes
        record["_translation"] = translation
        tasks.append(record)

    if args.dry_run:
        for record in tasks:
            record["status"] = "already_installed" if record["already_installed"] else "would_install"
            record["ok"] = True
        payload["ok"] = not payload["errors"]
        for record in payload["results"]:
            lines.append(_format_sync_line(record))
        return _finish_catalog_sync(args, payload, lines)

    steam_root = os.path.abspath(args.steam) if args.steam else (
        discovery.primary_root if discovery is not None else None
    )
    to_install = [r for r in tasks if not r["already_installed"]]
    was_running = bool(is_steam_running())
    if was_running and to_install:
        closed = shutdown_steam(steam_root, timeout=args.shutdown_timeout)
        payload["steam_closed"] = closed
        if not closed.get("ok"):
            payload["errors"].append(
                "Не удалось закрыть Steam: " + str(closed.get("error") or "неизвестная ошибка")
            )
            return _finish_catalog_sync(args, payload, lines)

    if to_install:
        if args.offline and steam_root:
            pref = set_steam_offline_preference(steam_root, True, backup_root=args.backup_dir, account=getattr(args, "account", None))
            payload["offline_preference"] = pref
            if not pref.get("ok"):
                payload["warnings"].append(
                    "Не удалось включить автономный режим: " + str(pref.get("error") or "неизвестная ошибка")
                )
        for record in to_install:
            app_id = record["app_id"]
            installed = install_schema(record["_data"], record["path"], app_id, args.backup_dir)
            if installed.get("ok"):
                record["status"] = "installed"
                record["ok"] = True
                record["backup_id"] = str((installed.get("backup") or {}).get("backup_id", ""))
            else:
                record["status"] = "error"
                record["errors"].extend(installed.get("errors") or ["установка не выполнена"])
                payload["errors"].append(f"App ID {app_id}: " + "; ".join(installed.get("errors") or ["установка не выполнена"]))
    for record in tasks:
        if record["already_installed"]:
            record["status"] = "already_installed"
            record["ok"] = True

    # Register every successful translation in the guard store (even if it was already in place).
    for record in tasks:
        if not record["ok"]:
            continue
        tr = record.get("_translation") or {}
        reg = _register_for_guard(
            record["app_id"],
            record["_data"],
            record["path"],
            payload["catalog_url"],
            original_bytes=record.get("_original"),
            target_language=tr.get("language") or record.get("language"),
            source_language=tr.get("source_language", "english"),
        )
        if reg:
            payload["registered"].append(reg)
        try:
            record_installed_profile(
                record["app_id"],
                str(tr.get("profile_id") or record.get("profile_id") or ""),
                team=str(tr.get("team") or record.get("team") or ""),
                applied_schema_sha256=sha256_bytes(record["_data"]),
                original_schema_sha256=sha256_bytes(record.get("_original") or b""),
            )
        except OSError:
            pass
        record.pop("_data", None)
        record.pop("_original", None)
        record.pop("_translation", None)

    if to_install and not args.no_relaunch and not payload["errors"]:
        launch = launch_steam(steam_root, offline=bool(args.offline))
        payload["launch"] = launch
        payload["relaunch"] = bool(launch.get("ok"))
        if launch.get("ok"):
            payload["steam_started"] = wait_for_steam_started(timeout=args.launch_timeout)
        else:
            payload["warnings"].append(
                "Steam не удалось запустить автоматически: " + str(launch.get("error") or "неизвестная ошибка")
            )
    if args.guard_autostart:
        res = install_autostart(force_offline=bool(args.guard_force_offline))
        payload["guard_autostart"] = res
        if not res.get("ok"):
            payload["warnings"].append(
                "Не удалось добавить хранитель в автозапуск: " + str(res.get("error") or "неизвестная ошибка")
            )

    payload["ok"] = not payload["errors"]
    for record in payload["results"]:
        lines.append(_format_sync_line(record))
    if payload["registered"]:
        lines.append(f"Зарегистрировано в хранителе: {len(payload['registered'])}")
    return _finish_catalog_sync(args, payload, lines)


def _format_sync_line(record: dict[str, Any]) -> str:
    label = {
        "installed": "установлен",
        "updated": "обновлён",
        "already_installed": "уже установлен",
        "would_install": "будет установлен",
        "skipped": "пропущен",
        "error": "ошибка",
    }.get(record.get("status"), str(record.get("status")))
    return f"  {record.get('app_id')}  {record.get('game')}: {label}" + (
        f" (полей: {record.get('changed')})" if record.get("changed") else ""
    ) + ("; ошибки: " + "; ".join(record.get("errors", [])) if record.get("errors") else "")


def _finish_catalog_sync(args: argparse.Namespace, payload: dict[str, Any], lines: list[str]) -> int:
    for record in payload.get("results", []):
        record.pop("_data", None)
        record.pop("_original", None)
        record.pop("_translation", None)
    if getattr(args, "json", False):
        _print_json(payload)
        return 0 if payload.get("ok") else 1
    if getattr(args, "quiet", False):
        if not payload.get("ok"):
            for err in payload.get("errors", []):
                sys.stderr.write("Ошибка: " + str(err) + "\n")
        return 0 if payload.get("ok") else 1
    header = f"Синхронизация каталога ({payload.get('language')}): {'OK' if payload.get('ok') else 'ошибка'}"
    if lines:
        sys.stdout.write(header + "\n" + "\n".join(lines) + "\n")
    return 0 if payload.get("ok") else 1


def cmd_guard(args: argparse.Namespace) -> int:
    if getattr(args, "apply_transfer", None):
        result = apply_stale_transfer(
            str(args.apply_transfer),
            store_root=args.store_root,
            backup_root=args.backup_dir,
            steam_root=args.steam,
        )
        payload = {"ok": bool(result.get("ok")), "command": "guard", "action": "apply-transfer", "result": result}
        if result.get("ok"):
            lines = [
                f"Безопасный перенос перевода для App ID {args.apply_transfer} установлен и проверен.",
                "  Файл: " + str(result.get("target_path", "")),
                "  Резервная копия новой схемы: "
                + str(((result.get("install") or {}).get("backup") or {}).get("backup_id", "—")),
            ]
        else:
            lines = ["Перенос перевода НЕ применён:"]
            lines.extend("  Ошибка: " + str(e) for e in result.get("errors", []))
        return _out(args, payload, lines)
    if getattr(args, "restore_loginusers", None):
        if args.steam:
            steam_root = os.path.abspath(args.steam)
        else:
            discovery = _make_discovery(None)
            steam_root = discovery.primary_root if discovery is not None else None
        if not steam_root:
            raise CliError("Не удалось определить папку Steam; укажите --steam")
        result = restore_loginusers_backup(steam_root, args.restore_loginusers)
        payload = {"ok": bool(result.get("ok")), "command": "guard", "action": "restore-loginusers", "result": result}
        if result.get("ok"):
            lines = [
                "loginusers.vdf восстановлен из резервной копии:",
                "  " + str(result.get("file", "")),
                "  SHA-256: " + str(result.get("sha256", "")),
            ]
        else:
            lines = ["Не удалось восстановить loginusers.vdf: " + str(result.get("error", "неизвестная ошибка"))]
        return _out(args, payload, lines)
    if args.install_autostart:
        result = install_autostart(force_offline=args.force_offline)
        payload = {"ok": bool(result.get("ok")), "command": "guard", "action": "install-autostart", "result": result}
        if result.get("ok"):
            lines = [
                "Автозапуск хранителя установлен (HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run):",
                "  " + str(result.get("command", "")),
                "Форсированный автономный режим Steam: " + ("включён" if args.force_offline else "выключен"),
            ]
        else:
            lines = ["Не удалось установить автозапуск хранителя: " + str(result.get("error", "неизвестная ошибка"))]
        return _out(args, payload, lines)
    if args.remove_autostart:
        result = remove_autostart()
        payload = {"ok": bool(result.get("ok")), "command": "guard", "action": "remove-autostart", "result": result}
        lines = ["Автозапуск хранителя удалён." if result.get("removed") else ("Автозапуск хранителя не был установлен." if result.get("ok") else "Ошибка: " + str(result.get("error")))]
        return _out(args, payload, lines)
    if args.autostart_status:
        result = autostart_status()
        payload = {"ok": True, "command": "guard", "action": "autostart-status", "result": result}
        if not result.get("supported"):
            lines = ["Автозапуск хранителя поддерживается только в Windows."]
        elif result.get("registered"):
            lines = ["Автозапуск хранителя установлен:", "  " + str(result.get("command", ""))]
        else:
            lines = ["Автозапуск хранителя не установлен."]
        return _out(args, payload, lines)
    if args.json and not args.once and not args.max_cycles:
        raise CliError("С --json укажите --once или --max-cycles (иначе команда работает постоянно и не может вернуть один JSON)")
    live_text = not args.json
    if live_text and not args.once and not args.max_cycles:
        sys.stdout.write(
            "Хранитель переводов запущен (интервал %.1f с; форсированный автономный режим Steam: %s). "
            "Ctrl+C — остановить.\n" % (args.interval, "да" if args.force_offline else "нет")
        )
        sys.stdout.flush()

    def on_cycle(result: dict[str, Any]) -> None:
        if not live_text:
            return
        for event in result.get("events", []):
            kind = event.get("type")
            if kind == "restored":
                sys.stdout.write(f"[{result.get('timestamp')}] Восстановлен перевод App ID {event.get('app_id')} в {event.get('target')}\n")
            elif kind == "offline_forced":
                sys.stdout.write(f"[{result.get('timestamp')}] Автономный режим Steam включён для следующего запуска ({event.get('steam_root')})\n")
            elif kind == "missing_target":
                sys.stdout.write(f"[{result.get('timestamp')}] Файл схемы для App ID {event.get('app_id')} не найден — пропущено\n")
            elif kind == "stale_schema":
                sys.stdout.write(
                    f"[{result.get('timestamp')}] App ID {event.get('app_id')}: схема изменилась — старый перевод НЕ восстановлен. "
                    f"Отчёт: {event.get('report_path')}; предложение: {event.get('proposed_path') or '—'}\n"
                )
            elif kind == "unreadable_schema":
                sys.stdout.write(
                    f"[{result.get('timestamp')}] App ID {event.get('app_id')}: файл схемы не разбирается — оставлен без изменений\n"
                )
        for error in result.get("errors", []):
            sys.stdout.write(f"[{result.get('timestamp')}] Ошибка: {error}\n")
        if result.get("events") or result.get("errors"):
            sys.stdout.flush()

    result = run_guard(
        once=args.once,
        max_cycles=args.max_cycles,
        interval=args.interval,
        force_offline=args.force_offline,
        account=getattr(args, "account", None),
        store_root=args.store_root,
        backup_root=args.backup_dir,
        steam_root=args.steam,
        on_cycle=on_cycle,
    )
    payload = {"ok": bool(result.get("ok", True)), "command": "guard", "result": result}
    lines = [
        f"Циклов: {result.get('cycles', 0)}; проверено переводов: {result.get('checked', 0)}; "
        f"восстановлено: {result.get('restored_total', 0)}; форсированный офлайн: {'да' if args.force_offline else 'нет'}; "
        f"Steam запущен: {'да' if result.get('steam_running') else 'нет'}",
    ]
    for event in result.get("events", []):
        if event.get("type") == "restored":
            lines.append(f"  Восстановлен перевод App ID {event.get('app_id')} → {event.get('target')}")
        elif event.get("type") == "offline_forced":
            lines.append(f"  Автономный режим Steam включён (следующий запуск будет офлайн): {event.get('steam_root')}")
        elif event.get("type") == "missing_target":
            lines.append(f"  App ID {event.get('app_id')}: файл схемы не найден")
        elif event.get("type") == "stale_schema":
            lines.append(
                f"  App ID {event.get('app_id')}: схема изменилась — старый перевод не восстановлен; "
                f"отчёт: {event.get('report_path')}; перенос: {event.get('proposed_path') or '—'}"
            )
        elif event.get("type") == "unreadable_schema":
            lines.append(f"  App ID {event.get('app_id')}: файл схемы не разбирается — оставлен без изменений")
    for error in result.get("errors", []):
        lines.append("  Ошибка: " + str(error))
    return _out(args, payload, lines)


def cmd_backups(args: argparse.Namespace) -> int:
    root = os.path.abspath(args.backup_dir or default_backup_root())
    records = list_backups(root, args.app_id)
    backup_dicts = annotate_current_file_states(records)
    payload = {
        "ok": True,
        "command": "backups",
        "backup_root": root,
        "backups": backup_dicts,
    }
    state_ru = {
        "installed": "установленный перевод",
        "original": "оригинал (если вы устанавливали перевод — вероятно, Steam перезаписал схему)",
        "changed": "файл изменён чем-то ещё",
        "missing": "файл отсутствует",
        "unknown": "неизвестно",
    }
    if not records:
        lines = [f"Резервных копий нет (папка: {root})"]
    else:
        lines = [f"Резервные копии ({root}):"]
        for r, d in zip(records, backup_dicts):
            exists = "файл на месте" if os.path.isfile(r.backup_path) else "ФАЙЛ ОТСУТСТВУЕТ"
            lines.append(
                f"  {r.backup_id}  App ID {r.app_id}  {r.created}  [{r.status}; копия: {exists}; {r.size} байт]"
            )
            lines.append(f"      оригинал: {r.original_path}")
            lines.append(f"      файл сейчас: {state_ru.get(d.get('current_file_state', ''), d.get('current_file_state', ''))}")
    return _out(args, payload, lines)


def cmd_restore(args: argparse.Namespace) -> int:
    root = args.backup_dir
    record = None
    if args.backup_id:
        record = get_backup(args.backup_id, root, args.app_id)
    elif args.app_id:
        records = list_backups(root, args.app_id)
        if not records:
            raise CliError(f"Для App ID {args.app_id} нет резервных копий")
        record = records[0]
    else:
        raise CliError("Укажите ID резервной копии или --app-id (будет восстановлена последняя копия)")
    report = restore_backup(record, target_path=args.to, backup_root=root)
    payload = {"command": "restore", **report}
    if report.get("ok"):
        lines = [
            f"Восстановлено из копии {report.get('backup_id')}: {report.get('target_path')}",
            f"SHA-256: {report.get('sha256')} (совпадает с резервной копией, файл разбирается)",
        ]
    else:
        lines = [f"Восстановление НЕ выполнено (копия {report.get('backup_id')}):"] + [
            "Ошибка: " + e for e in report.get("errors", [])
        ]
    return _out(args, payload, lines)


def cmd_diff(args: argparse.Namespace) -> int:
    a_bytes = _read_bytes(args.a)
    b_bytes = _read_bytes(args.b)
    try:
        result = diff_schemas(a_bytes, b_bytes)
    except KVParseError as exc:
        raise CliError(f"Не удалось разобрать один из файлов: {exc}") from exc
    payload = {"command": "diff", **result}
    lines = [
        f"A: {args.a} — {result['a']['gamename']} (App ID {result['a']['app_id']}), достижений {result['a']['achievements']}",
        f"B: {args.b} — {result['b']['gamename']} (App ID {result['b']['app_id']}), достижений {result['b']['achievements']}",
        f"Файлы побайтово равны: {'да' if result['binary_equal'] else 'нет'}; изменённых значений: {len(result['changed'])}; "
        f"добавлено элементов: {len(result['added'])}; удалено: {len(result['removed'])}",
    ]
    for change in result["changed"][:200]:
        lines.append(
            f"  [{change['language']}] {change['key']}/{change['field']}: {change['old']!r} → {change['new']!r}"
        )
    if len(result["changed"]) > 200:
        lines.append(f"  … и ещё {len(result['changed']) - 200}")
    return _out(args, payload, lines)


def cmd_languages(args: argparse.Namespace) -> int:
    langs = catalogue()
    payload = {"ok": True, "command": "languages", "languages": langs}
    lines = ["Языки Steam, поддерживаемые инструментом (Russian — первого класса; доступны и любые другие ключи из схемы):"]
    for lang in langs:
        lines.append(f"  {lang['code']:<12} {lang['russian']} / {lang['native']}" + ("" if lang["steam_api"] else "  (нет в списке Web API)"))
    return _out(args, payload, lines)


# ----------------------------------------------------------------------
# batch commands
# ----------------------------------------------------------------------
def _select_schemas(args: argparse.Namespace) -> list[tuple[str, str]]:
    """Return list of (app_id, schema_path, name) for batch extraction."""
    discovery = _make_discovery(args.steam)
    if args.steam and discovery is None:
        raise CliError("Steam не найден")
    selected: list[tuple[str, str, str]] = []
    if args.app_ids:
        if discovery is None:
            # allow plain file names only via --files? For app ids Steam is required.
            raise CliError("Steam не найден; для --app-ids нужен доступ к папке appcache/stats или укажите --steam")
        for raw in args.app_ids.split(","):
            app_id = raw.strip()
            if not app_id:
                continue
            game = discovery.find_game(app_id)
            if game is None or not game.schema_path:
                raise CliError(f"Схема для App ID {app_id} не найдена")
            selected.append((app_id, game.schema_path, game.name))
    elif args.all:
        if discovery is None:
            raise CliError("Steam не найден. Укажите --steam путь_к_Steam")
        for game in discovery.scan():
            if game.schema_path and game.likely_has_achievements:
                selected.append((game.app_id, game.schema_path, game.name))
    else:
        raise CliError("Укажите --all или --app-ids 620,440,...")
    return selected


def cmd_batch_extract(args: argparse.Namespace) -> int:
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    selected = _select_schemas(args)
    fmt = args.format
    if fmt == "yaml" and not yaml_available():
        raise CliError("PyYAML не установлен: pip install PyYAML")
    results: list[dict[str, Any]] = []
    ok_all = True
    for app_id, schema_path, name in selected:
        entry: dict[str, Any] = {"app_id": app_id, "name": name, "schema": schema_path, "ok": False}
        try:
            data = _read_bytes(schema_path)
            project = LocalizationProject.from_schema_bytes(
                data,
                source_language=args.source_language,
                target_language=args.target_language,
                path=schema_path,
            )
            stats = project.stats()
            entry["stats"] = stats
            if not project.items:
                entry["ok"] = True
                entry["skipped"] = "no_achievements"
                entry["output"] = None
                results.append(entry)
                continue
            ext = {"csv": "csv", "json": "json", "yaml": "yaml"}[fmt]
            filename = f"{app_id}_{_safe_filename(project.gamename or name)}.{ext}"
            output = os.path.join(out_dir, filename)
            if fmt == "csv":
                from ..formats import export_csv_flat, export_csv_wide

                if args.layout == "wide":
                    export_csv_wide(project, output)
                else:
                    export_csv_flat(project, output)
            elif fmt == "yaml":
                from ..formats import export_yaml

                export_yaml(project, output)
            else:
                project.save(output)
            entry.update({"ok": True, "output": output, "format": fmt})
        except Exception as exc:  # noqa: BLE001 - batch must continue on single failures
            entry["error"] = str(exc)
            ok_all = False
        results.append(entry)
    summary_path = os.path.join(out_dir, "batch_summary.json")
    succeeded = sum(1 for r in results if r.get("ok"))
    payload = {
        "ok": ok_all,
        "command": "batch-extract",
        "out": out_dir,
        "summary_file": summary_path,
        "count": len(results),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
    }
    with open(summary_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    lines = [f"Пакетное извлечение ({fmt}): {succeeded} из {len(results)} успешно; папка: {out_dir}"]
    for r in results:
        if r.get("skipped") == "no_achievements":
            lines.append(f"  {r['app_id']:>8}  {r['name']}: пропущено (нет достижений)")
        elif r.get("ok"):
            s = r.get("stats", {})
            lines.append(
                f"  {r['app_id']:>8}  {r['name']}: {s.get('achievements')} достижений, полей {s.get('fields_total')} → {os.path.basename(r.get('output') or '')}"
            )
        else:
            lines.append(f"  {r['app_id']:>8}  {r['name']}: ОШИБКА — {r.get('error')}")
    lines.append(f"Сводка: {summary_path}")
    return _out(args, payload, lines)


def _find_project_files(directory: str) -> list[str]:
    found: list[str] = []
    for path in sorted(glob.glob(os.path.join(directory, "**", "*.json"), recursive=True)):
        base = os.path.basename(path).lower()
        if base in ("batch_summary.json", "summary.json"):
            continue
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and (data.get("format") == FORMAT_NAME or ("items" in data and "app_id" in data)):
            found.append(path)
    return found


def _find_original_for_batch(
    project: LocalizationProject,
    project_path: str,
    original_dir: Optional[str],
    discovery: Optional[SteamDiscovery],
) -> Optional[str]:
    candidates: list[str] = []
    if original_dir:
        base = os.path.abspath(original_dir)
        if project.schema_filename:
            candidates.append(os.path.join(base, project.schema_filename))
        if project.app_id:
            candidates.append(os.path.join(base, f"UserGameStatsSchema_{project.app_id}.bin"))
    if project.schema_path:
        candidates.append(project.schema_path)
    base = os.path.dirname(os.path.abspath(project_path))
    if project.schema_filename:
        candidates.append(os.path.join(base, project.schema_filename))
    if project.app_id:
        candidates.append(os.path.join(base, f"UserGameStatsSchema_{project.app_id}.bin"))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return os.path.abspath(cand)
    if discovery is not None and project.app_id:
        game = discovery.find_game(project.app_id)
        if game is not None and game.schema_path and os.path.isfile(game.schema_path):
            return game.schema_path
    return None


def cmd_batch_build(args: argparse.Namespace) -> int:
    projects_dir = os.path.abspath(args.projects)
    out_dir = os.path.abspath(args.out)
    if not os.path.isdir(projects_dir):
        raise CliError(f"Папка с проектами не найдена: {projects_dir}")
    os.makedirs(out_dir, exist_ok=True)
    discovery = _make_discovery(args.steam)
    files = _find_project_files(projects_dir)
    if not files:
        raise CliError(f"В папке {projects_dir} не найдено файлов проектов (JSON с format={FORMAT_NAME!r})")
    results: list[dict[str, Any]] = []
    ok_all = True
    for path in files:
        entry: dict[str, Any] = {"project": path, "ok": False}
        try:
            project = _load_project(path)
            entry["app_id"] = project.app_id
            entry["gamename"] = project.gamename
            original_path = _find_original_for_batch(project, path, args.original_dir, discovery)
            if not original_path:
                raise CliError(
                    "Исходная схема не найдена (укажите --original-dir с оригиналами UserGameStatsSchema_<id>.bin)"
                )
            original_bytes = _read_bytes(original_path)
            result, report = project.build_with_report(original_bytes, allow_legacy_conversion=args.convert_legacy)
            entry["original"] = original_path
            entry["report"] = report
            if not result.ok or result.data is None:
                entry["error"] = "; ".join(report.get("errors", [])) or "сборка не удалась"
                ok_all = False
                results.append(entry)
                continue
            filename = os.path.basename(original_path)
            if not re.match(r"^UserGameStatsSchema_\d+\.bin$", filename, re.IGNORECASE) and project.app_id:
                filename = f"UserGameStatsSchema_{project.app_id}.bin"
            output = os.path.join(out_dir, filename)
            atomic_write(output, result.data)
            verification = _verify_written_file(output, result.data)
            entry.update(
                {
                    "output": output,
                    "ok": bool(verification.get("bytes_equal") and verification.get("parses")),
                    "changed": report.get("changed"),
                    "identical_to_original": result.identical_to_original,
                    "output_verification": verification,
                    "size": len(result.data),
                }
            )
            if not entry["ok"]:
                entry["error"] = "записанный файл не прошёл проверку перечитыванием"
                ok_all = False
        except Exception as exc:  # noqa: BLE001 - batch must continue
            entry["error"] = str(exc)
            ok_all = False
        results.append(entry)
    summary_path = os.path.join(out_dir, "batch_summary.json")
    succeeded = sum(1 for r in results if r.get("ok"))
    payload = {
        "ok": ok_all,
        "command": "batch-build",
        "projects_dir": projects_dir,
        "out": out_dir,
        "summary_file": summary_path,
        "count": len(results),
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
    }
    with open(summary_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    lines = [f"Пакетная сборка: {succeeded} из {len(results)} успешно; результаты: {out_dir}"]
    for r in results:
        if r.get("ok"):
            lines.append(
                f"  {r.get('app_id', '?'):>8}  {r.get('gamename', '')}: изменено полей {r.get('changed')} → {os.path.basename(r.get('output', ''))}"
            )
        else:
            lines.append(f"  {os.path.basename(r.get('project', '?'))}: ОШИБКА — {r.get('error')}")
    lines.append(f"Сводка: {summary_path}")
    return _out(args, payload, lines)


# ======================================================================
# parser
# ======================================================================


# ======================================================================
# library workspace commands
# ======================================================================
def _load_library(path: str) -> TranslationLibrary:
    try:
        return TranslationLibrary.load(path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise CliError(f"Не удалось открыть библиотеку {path}: {exc}") from exc


def cmd_library_init(args: argparse.Namespace) -> int:
    path = os.path.abspath(args.library)
    if os.path.exists(path) and not args.force:
        raise CliError(f"Файл библиотеки уже существует: {path} (используйте --force для перезаписи)")
    library = TranslationLibrary(
        profile_id=args.profile,
        team=args.team,
        language=normalize_language(args.lang or "russian") or "russian",
        created_at=args.created_at or None,
        description=args.description or "",
        license=args.license or "",
        rules_url=args.rules_url or "",
        glossary_url=args.glossary_url or "",
    )
    library.save(path)
    payload = {"ok": True, "command": "library-init", "library": path, "profile_id": library.profile_id, "team": library.team}
    return _out(args, payload, [f"Библиотека создана: {path}", f"  Профиль: {library.profile_id} ({library.team}), язык: {library.language}"])


def cmd_library_status(args: argparse.Namespace) -> int:
    library = _load_library(args.library)
    games = []
    for app_id in sorted(library.games):
        game = library.games[app_id]
        entries = game.get("entries") or {}
        games.append({"app_id": app_id, "game": game.get("game", ""), "achievements": len(entries), "fields": sum(len(v) for v in entries.values()), "updated_at": game.get("updated_at", "")})
    payload = {"ok": True, "command": "library-status", "library": os.path.abspath(args.library), "profile_id": library.profile_id, "team": library.team, "language": library.language, "games": games}
    lines = [f"Библиотека: {args.library}", f"  Профиль: {library.profile_id} ({library.team}), язык: {library.language}", f"  Игр с переводом: {len(games)}"]
    for g in games:
        lines.append(f"  {g['app_id']}  {g['game']}  достижений: {g['achievements']}  полей: {g['fields']}")
    return _out(args, payload, lines)


def cmd_library_set(args: argparse.Namespace) -> int:
    library = _load_library(args.library)
    project = _load_project(args.project)
    count = library.set_game_from_project(project)
    library.save(args.library)
    payload = {"ok": True, "command": "library-set", "library": os.path.abspath(args.library), "app_id": project.app_id, "game": project.gamename, "entries": count}
    return _out(args, payload, [f"Игра {project.gamename or project.app_id} (App ID {project.app_id}) сохранена в библиотеку: {count} переведённых достижений."])


def cmd_library_export(args: argparse.Namespace) -> int:
    library = _load_library(args.library)
    app_id = str(args.app_id)
    discovery = _make_discovery(args.steam)
    if args.schema:
        schema_path = resolve_schema_path(args.schema, discovery)
    else:
        schema_path = resolve_schema_path(app_id, discovery)
    project = library.open_game(app_id, schema_path)
    out = os.path.abspath(args.output) if args.output else None
    if out:
        project.save(out)
    payload = {"ok": True, "command": "library-export", "library": os.path.abspath(args.library), "app_id": app_id, "schema": schema_path, "output": out, "stats": project.stats()}
    return _out(args, payload, [f"Игра {app_id} открыта из библиотеки: {len(project.items)} элементов" + (f", проект сохранён: {out}" if out else "")])


def cmd_library_publish(args: argparse.Namespace) -> int:
    library = _load_library(args.library)
    result = library.publish_catalog(args.out, version=args.version)
    payload = {"ok": True, "command": "library-publish", **result}
    lines = [f"Каталог опубликован: {result['catalog']} (профиль {result['profile_id']}, игр: {result['games']})"]
    return _out(args, payload, lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="AchLocalizer: локализация достижений Steam (бинарные схемы UserGameStatsSchema_*.bin).",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="КОМАНДА")

    def add(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text, description=help_text)
        p.add_argument("--json", action="store_true", help="машиночитаемый вывод в JSON")
        return p

    # discover
    p = add("discover", "найти установленный Steam, библиотеки, игры и схемы достижений")
    p.add_argument("--steam", help="путь к папке Steam (по умолчанию определяется автоматически)")
    p.add_argument("--all", action="store_true", help="показать также установленные игры без загруженной схемы")
    p.set_defaults(func=cmd_discover)

    # info
    p = add("info", "показать сведения о схеме (путь к .bin или App ID)")
    p.add_argument("schema", help="путь к UserGameStatsSchema_<id>.bin или App ID")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--list", action="store_true", help="показать список достижений")
    p.set_defaults(func=cmd_info)

    # validate
    p = add("validate", "проверить бинарную схему и побайтовую пересборку")
    p.add_argument("path", help="путь к .bin-файлу схемы")
    p.set_defaults(func=cmd_validate)

    # extract
    p = add("extract", "извлечь достижения схемы в проект (JSON) или таблицу (CSV/YAML)")
    p.add_argument("schema", help="путь к .bin или App ID")
    p.add_argument("-o", "--output", required=True, help="выходной файл (.json — проект, .csv — таблица, .yaml — YAML)")
    p.add_argument("--format", choices=["auto", "json", "csv", "yaml"], default="auto", help="формат (по умолчанию по расширению)")
    p.add_argument("--layout", choices=["flat", "wide"], default="flat", help="раскладка CSV (flat — по полю на строку, wide — по достижению)")
    p.add_argument("--target-language", "--lang", dest="target_language", default="russian", help="язык перевода (по умолчанию russian)")
    p.add_argument("--source-language", default="english", help="исходный язык (по умолчанию english)")
    p.add_argument("--steam", help="путь к папке Steam")
    p.set_defaults(func=cmd_extract)

    # export
    p = add("export", "конвертировать проект JSON в CSV/JSON/YAML для переводчиков")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("-o", "--output", required=True, help="выходной файл (.csv/.json/.yaml)")
    p.add_argument("--format", choices=["auto", "csv", "json", "yaml"], default="auto")
    p.add_argument("--layout", choices=["flat", "wide"], default="flat")
    p.set_defaults(func=cmd_export)

    # import
    p = add("import", "импортировать переводы (CSV/JSON/YAML) в проект по стабильным ID")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("file", help="CSV/JSON/YAML с переводами")
    p.add_argument("--format", choices=["auto", "csv", "json", "yaml"], default="auto")
    p.add_argument("--force-language", action="store_true", help="импортировать даже если язык перевода в файле не совпадает с языком проекта")
    p.add_argument("--dry-run", action="store_true", help="только показать, что было бы импортировано, не сохранять проект")
    p.set_defaults(func=cmd_import)

    # build
    p = add("build", "собрать изменённую схему в отдельный файл (оригинал не изменяется)")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("-o", "--output", required=True, help="выходной .bin (не должен совпадать с оригиналом)")
    p.add_argument("--original", help="исходная схема (.bin или App ID); по умолчанию берётся из проекта/Steam")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--convert-legacy", action="store_true", help="разрешить преобразование legacy-строк в языковые карты (осторожно)")
    p.set_defaults(func=cmd_build)

    # apply
    p = add("apply", "применить переводы (CSV/JSON/YAML) к схеме за один шаг: собрать файл или установить")
    p.add_argument("schema", help="путь к .bin или App ID")
    p.add_argument("translations", help="CSV/JSON/YAML с переводами")
    p.add_argument("-o", "--output", help="куда записать собранный .bin (без установки в Steam)")
    p.add_argument("--install", action="store_true", help="установить прямо в схему Steam с резервной копией и проверкой")
    p.add_argument("--format", choices=["auto", "csv", "json", "yaml"], default="auto")
    p.add_argument("--target-language", "--lang", dest="target_language", default="russian")
    p.add_argument("--source-language", default="english")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--backup-dir", help="папка для резервных копий")
    p.add_argument("--convert-legacy", action="store_true")
    p.set_defaults(func=cmd_apply)

    # install
    p = add("install", "собрать и установить перевод в схему Steam (резервная копия + проверка + откат при ошибке)")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("--original", help="исходная схема (.bin); по умолчанию из проекта/Steam")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--backup-dir", help="папка для резервных копий (по умолчанию %LOCALAPPDATA%\\AchLocalizer\\backups)")
    p.add_argument("--convert-legacy", action="store_true")
    p.set_defaults(func=cmd_install)

    # auto-install
    p = add(
        "auto-install",
        "автоматическая установка: закрыть Steam → установить перевод → запустить Steam в автономном режиме → "
        "проследить, чтобы схема не была затёрта",
    )
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("--original", help="исходная схема (.bin); по умолчанию из проекта/Steam")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--backup-dir", help="папка для резервных копий")
    p.add_argument("--convert-legacy", action="store_true")
    p.add_argument("--no-relaunch", action="store_true", help="не перезапускать Steam (только закрыть и установить)")
    p.add_argument("--offline", action="store_true", help="включить автономный режим Steam (WantsOfflineMode=1 в loginusers.vdf) и запустить с -offlinemode; по умолчанию Steam запускается онлайн, а перевод защищает сторож")
    p.add_argument("--account", help="SteamID64, AccountName или PersonaName аккаунта для --offline (по умолчанию — MostRecent=1, если он один)")
    p.add_argument("--guard-seconds", type=float, default=30.0, help="сколько секунд следить за схемой после запуска Steam (по умолчанию 30)")
    p.add_argument("--shutdown-timeout", type=float, default=45.0, help="сколько секунд ждать закрытия Steam (по умолчанию 45)")
    p.add_argument("--launch-timeout", type=float, default=30.0, help="сколько секунд ждать появления процесса Steam (по умолчанию 30)")
    p.add_argument("--reapply-attempts", type=int, default=3, help="сколько раз повторно применять перевод, если Steam его затёр (по умолчанию 3)")
    p.set_defaults(func=cmd_auto_install)

    # library workspace
    p = add("library-init", "создать библиотеку команды (один workspace на все игры)")
    p.add_argument("library", help="путь к library.json")
    p.add_argument("--profile", required=True, help="id профиля/команды (латиница, дефисы)")
    p.add_argument("--team", required=True, help="название команды")
    p.add_argument("--lang", default="russian", help="язык перевода (по умолчанию russian)")
    p.add_argument("--created-at", help="дата создания профиля (ISO UTC; по умолчанию сейчас)")
    p.add_argument("--description", default="", help="описание перевода")
    p.add_argument("--license", default="", help="лицензия перевода")
    p.add_argument("--rules-url", default="", help="ссылка на правила команды")
    p.add_argument("--glossary-url", default="", help="ссылка на глоссарий команды")
    p.add_argument("--force", action="store_true", help="перезаписать существующий файл")
    p.set_defaults(func=cmd_library_init)

    p = add("library-status", "показать все переведённые игры библиотеки")
    p.add_argument("library", help="путь к library.json")
    p.set_defaults(func=cmd_library_status)

    p = add("library-set", "сохранить текущий проект игры в библиотеку команды (только изменённые строки)")
    p.add_argument("library", help="путь к library.json")
    p.add_argument("project", help="файл проекта игры (JSON)")
    p.set_defaults(func=cmd_library_set)

    p = add("library-export", "открыть игру из библиотеки как проект редактора")
    p.add_argument("library", help="путь к library.json")
    p.add_argument("app_id", help="App ID игры")
    p.add_argument("--schema", help="исходная схема .bin (по умолчанию ищется в Steam)")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("-o", "--output", help="куда сохранить project JSON")
    p.set_defaults(func=cmd_library_export)

    p = add("library-publish", "опубликовать все игры библиотеки в каталог v2 (teams/<profile>)")
    p.add_argument("library", help="путь к library.json")
    p.add_argument("--out", default="catalog", help="корень каталога")
    p.add_argument("--version", default="1.0.0", help="версия перевода")
    p.set_defaults(func=cmd_library_publish)

    # catalog-bundle
    p = add("catalog-bundle", "собрать файл перевода для общего каталога из проекта редактора (translation.json)")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("--out", default="catalog", help="корень каталога (файл будет сохранён в <out>/teams/<profile>/games/<appid>.json)")
    p.add_argument("--profile", default="default", help="id профиля/команды перевода (латиница, дефисы)")
    p.add_argument("--team", default="Default", help="название команды перевода")
    p.add_argument("--version", default="1.0.0", help="версия перевода (по умолчанию 1.0.0)")
    p.add_argument("--license", default="", help="лицензия перевода (например, CC-BY-4.0)")
    p.add_argument("--author", action="append", default=[], help="автор перевода (можно несколько раз)")
    p.add_argument("--updated-at", help="дата обновления (ISO 8601; по умолчанию сейчас)")
    p.add_argument("--game", help="название игры (по умолчанию из проекта)")
    p.add_argument("--description", help="краткое описание перевода")
    p.set_defaults(func=cmd_catalog_bundle)

    # catalog-index
    p = add("catalog-index", "проверить переводы каталога и собрать index.json")
    p.add_argument("catalog_dir", help="папка каталога, содержащая games/<appid>/<lang>.json")
    p.add_argument("-o", "--output", help="куда записать index.json (по умолчанию <catalog_dir>/index.json)")
    p.add_argument("--base-url", default="", help="базовый URL для ссылок на переводы (например, GitHub Pages)")
    p.add_argument("--generated-at", help="время генерации (ISO 8601; по умолчанию сейчас)")
    p.set_defaults(func=cmd_catalog_index)

    # catalog-install
    p = add(
        "catalog-install",
        "установить перевод из общего каталога или локального translation.json: собрать из локальной схемы → "
        "установить в Steam → зарегистрировать в хранителе (тихий режим для установщика — --quiet)",
    )
    p.add_argument("app_id", nargs="?", help="App ID игры (необязателен, если указан --translation-file)")
    p.add_argument("--lang", default=None, help="язык перевода (по умолчанию russian при поиске в каталоге)")
    p.add_argument("--profile", default="", help="id профиля/команды перевода в каталоге")
    p.add_argument("--translation-file", help="локальный файл translation.json (без обращения к сети)")
    p.add_argument("--catalog-url", help="URL index.json каталога (по умолчанию ACHLOC_CATALOG_URL или публичный каталог)")
    p.add_argument("--cache-dir", help="папка кэша каталога")
    p.add_argument("--refresh", action="store_true", help="загрузить каталог заново, не используя кэш")
    p.add_argument("--original", help="исходная схема (.bin или App ID); по умолчанию ищется в Steam")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--backup-dir", help="папка для резервных копий")
    p.add_argument("--convert-legacy", action="store_true")
    p.add_argument("-o", "--output", help="только собрать .bin в файл, не устанавливать в Steam")
    p.add_argument("--no-relaunch", action="store_true", help="не перезапускать Steam после установки")
    p.add_argument("--offline", action="store_true", help="включить автономный режим Steam (WantsOfflineMode=1) и запустить с -offlinemode")
    p.add_argument("--account", help="аккаунт Steam для --offline (по умолчанию MostRecent=1)")
    p.add_argument("--guard-seconds", type=float, default=30.0)
    p.add_argument("--shutdown-timeout", type=float, default=45.0)
    p.add_argument("--launch-timeout", type=float, default=30.0)
    p.add_argument("--reapply-attempts", type=int, default=3)
    p.add_argument("--guard-autostart", action="store_true", help="добавить хранитель в автозапуск Windows")
    p.add_argument("--guard-force-offline", action="store_true", help="в автозапуске хранителя включить форсированный офлайн Steam")
    p.add_argument("--quiet", action="store_true", help="тихий режим для установщика: ничего не печатать (кроме ошибок в stderr)")
    p.set_defaults(func=cmd_catalog_install)

    # catalog-sync
    p = add(
        "catalog-sync",
        "установить/обновить все доступные переводы каталога для установленных игр Steam за один запуск "
        "(компаньон/установщик; --dry-run, --quiet, --guard-autostart)",
    )
    p.add_argument("--lang", default="russian", help="язык перевода (по умолчанию russian)")
    p.add_argument("--profile", default="", help="id профиля/команды перевода (только игры с этим профилем)")
    p.add_argument("--catalog-url", help="URL index.json каталога")
    p.add_argument("--cache-dir", help="папка кэша каталога")
    p.add_argument("--refresh", action="store_true", help="загрузить каталог заново")
    p.add_argument("--app-ids", help="только указанные App ID через запятую")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--backup-dir", help="папка резервных копий")
    p.add_argument("--convert-legacy", action="store_true")
    p.add_argument("--dry-run", action="store_true", help="только показать, что будет установлено")
    p.add_argument("--offline", action="store_true", help="включить автономный режим Steam")
    p.add_argument("--account", help="аккаунт Steam для --offline (по умолчанию MostRecent=1)")
    p.add_argument("--no-relaunch", action="store_true", help="не перезапускать Steam")
    p.add_argument("--shutdown-timeout", type=float, default=45.0)
    p.add_argument("--launch-timeout", type=float, default=30.0)
    p.add_argument("--guard-autostart", action="store_true", help="добавить хранитель в автозапуск Windows")
    p.add_argument("--guard-force-offline", action="store_true")
    p.add_argument("--quiet", action="store_true", help="тихий режим (только ошибки в stderr)")
    p.set_defaults(func=cmd_catalog_sync)

    # guard
    p = add(
        "guard",
        "хранитель переводов: поддерживает установленные переводы в схеме и (опционально) форсирует автономный "
        "режим Steam при каждом перезапуске; умеет ставиться в автозапуск Windows",
    )
    p.add_argument("--once", action="store_true", help="выполнить один цикл и выйти")
    p.add_argument("--interval", type=float, default=2.0, help="интервал опроса в секундах (по умолчанию 2)")
    p.add_argument("--max-cycles", type=int, default=None, help="остановиться после N циклов (для тестов/скриптов)")
    p.add_argument("--force-offline", dest="force_offline", action="store_true", default=False, help="форсировать автономный режим Steam при каждом перезапуске (по умолчанию выключено: Steam онлайн, хранитель восстанавливает схему)")
    p.add_argument("--no-force-offline", dest="force_offline", action="store_false", help="не трогать автономный режим Steam, только восстанавливать переводы (режим по умолчанию)")
    p.add_argument("--store-root", help="папка с зарегистрированными переводами (по умолчанию %%LOCALAPPDATA%%\\AchLocalizer\\installed)")
    p.add_argument("--backup-dir", help="папка резервных копий (в т.ч. loginusers.vdf)")
    p.add_argument("--account", help="SteamID64, AccountName или PersonaName для форсированного офлайна (по умолчанию — MostRecent=1)")
    p.add_argument("--restore-loginusers", metavar="BACKUP_VDF", help="восстановить loginusers.vdf из резервной копии и выйти")
    p.add_argument("--apply-transfer", metavar="APP_ID", help="применить безопасно перенесённый перевод (proposed.bin) после обновления схемы и выйти")
    p.add_argument("--steam", help="путь к папке Steam")
    p.add_argument("--install-autostart", action="store_true", help="прописать хранитель в автозапуск Windows (HKCU Run)")
    p.add_argument("--remove-autostart", action="store_true", help="убрать хранитель из автозапуска Windows")
    p.add_argument("--autostart-status", action="store_true", help="показать, установлен ли автозапуск хранителя")
    p.set_defaults(func=cmd_guard)

    # weblate-export
    p = add("weblate-export", "экспортировать проект в Gettext PO со стабильными msgctxt-ID для Weblate")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("-o", "--output", required=True, help="выходной .po файл")
    p.add_argument("--weblate-language", help="код языка Weblate (по умолчанию определяется из языка проекта: russian → ru)")
    p.set_defaults(func=cmd_weblate_export)

    # weblate-import
    p = add("weblate-import", "импортировать переводы из PO-файла Weblate в проект по стабильным ID")
    p.add_argument("project", help="файл проекта (JSON)")
    p.add_argument("po_file", help="PO-файл, полученный из Weblate")
    p.add_argument("--dry-run", action="store_true", help="только показать результат, не сохранять проект")
    p.add_argument("--force-language", action="store_true", help="игнорировать несовпадение языка PO и проекта")
    p.set_defaults(func=cmd_weblate_import)

    # weblate-pull
    p = add("weblate-pull", "скачать PO-файл перевода из Weblate API (токен из WEBLATE_TOKEN)")
    p.add_argument("project_slug", help="slug проекта Weblate")
    p.add_argument("component_slug", help="slug компонента Weblate")
    p.add_argument("--lang", required=True, help="код языка Weblate (ru, de, uk, ...)")
    p.add_argument("-o", "--output", required=True, help="куда сохранить .po")
    p.add_argument("--url", help="базовый URL Weblate (или WEBLATE_URL)")
    p.set_defaults(func=cmd_weblate_pull)

    # weblate-push
    p = add("weblate-push", "загрузить PO-файл в Weblate API (токен из WEBLATE_TOKEN)")
    p.add_argument("project_slug", help="slug проекта Weblate")
    p.add_argument("component_slug", help="slug компонента Weblate")
    p.add_argument("po_file", help="PO-файл для загрузки")
    p.add_argument("--lang", required=True, help="код языка Weblate (ru, de, uk, ...)")
    p.add_argument("--upload-method", default="translate", choices=["translate", "replace", "add", "suggest", "approve"], help="метод загрузки Weblate (по умолчанию translate — без удаления переводов)")
    p.add_argument("--url", help="базовый URL Weblate (или WEBLATE_URL)")
    p.set_defaults(func=cmd_weblate_push)

    # backups
    p = add("backups", "показать резервные копии схем")
    p.add_argument("--app-id", help="только для указанного App ID")
    p.add_argument("--backup-dir", help="папка с резервными копиями")
    p.set_defaults(func=cmd_backups)

    # restore
    p = add("restore", "восстановить оригинальную схему из резервной копии")
    p.add_argument("backup_id", nargs="?", help="ID резервной копии (необязательно, если указан --app-id)")
    p.add_argument("--app-id", help="восстановить последнюю копию для этого App ID")
    p.add_argument("--backup-dir", help="папка с резервными копиями")
    p.add_argument("--to", help="записать восстановленный файл по другому пути (папка должна существовать)")
    p.set_defaults(func=cmd_restore)

    # diff
    p = add("diff", "сравнить две схемы (по достижениям и языкам)")
    p.add_argument("a", help="первый .bin")
    p.add_argument("b", help="второй .bin")
    p.set_defaults(func=cmd_diff)

    # languages
    p = add("languages", "список языковых кодов Steam")
    p.set_defaults(func=cmd_languages)

    # batch-extract
    p = add("batch-extract", "пакетно извлечь достижения множества игр в файлы для переводчиков")
    p.add_argument("--out", required=True, help="папка для результатов")
    p.add_argument("--all", action="store_true", help="все найденные игры со схемами достижений")
    p.add_argument("--app-ids", help="список App ID через запятую (например, 620,440)")
    p.add_argument("--format", choices=["csv", "json", "yaml"], default="json", help="формат выходных файлов (по умолчанию json)")
    p.add_argument("--layout", choices=["flat", "wide"], default="flat", help="раскладка CSV")
    p.add_argument("--target-language", "--lang", dest="target_language", default="russian")
    p.add_argument("--source-language", default="english")
    p.add_argument("--steam", help="путь к папке Steam")
    p.set_defaults(func=cmd_batch_extract)

    # batch-build
    p = add("batch-build", "пакетно собрать схемы из папки проектов JSON в отдельную папку")
    p.add_argument("--projects", required=True, help="папка с проектами (JSON, ищутся рекурсивно)")
    p.add_argument("--out", required=True, help="папка для собранных .bin")
    p.add_argument("--original-dir", help="папка с оригинальными UserGameStatsSchema_<id>.bin")
    p.add_argument("--steam", help="путь к папке Steam (для поиска оригиналов)")
    p.add_argument("--convert-legacy", action="store_true")
    p.set_defaults(func=cmd_batch_build)

    return parser


def _configure_stdio() -> None:
    """Make Cyrillic CLI output safe on Windows consoles/pipes with legacy codepages."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "").replace("_", "")
        if encoding.startswith("utf"):
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: Optional[list[str]] = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    command = getattr(args, "command", "?")
    try:
        return int(args.func(args))
    except (CliError, TranslationFormatError, BackupError, KVParseError, SteamNotFoundError, FileNotFoundError, ValueError, OSError, WeblateError) as exc:
        return _fail(args, command, str(exc))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
