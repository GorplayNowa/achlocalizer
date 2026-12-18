# Командная строка `achloc`

Запуск: `achloc <команда> [параметры]` (после `pip install -e .`) или `python -m achlocalizer.cli <команда> ...` (без установки, с `PYTHONPATH=src`). Глобальные параметры: `--help`, `--version`.

Общие соглашения:

- `--json` доступен у **каждой** команды и печатает в stdout один JSON-объект; человекочитаемый текст в этом режиме не выводится. Успех — `{"ok": true, ...}`, ошибка — `{"ok": false, "command": "...", "error": "..."}`.
- Код возврата: `0` — успех; `1` — операция не выполнена (подробности в JSON/тексте); `2` — ошибка разбора аргументов (argparse).
- `<schema>` в командах — путь к `.bin` **или** числовой App ID (тогда схема ищется через Steam).
- `--steam PATH` — явный путь к папке Steam (по умолчанию определяется автоматически: реестр, стандартные пути).
- `--backup-dir DIR` — папка резервных копий (по умолчанию `%LOCALAPPDATA%\AchLocalizer\backups`; переменная окружения `ACHLOC_BACKUP_DIR`).
- Язык перевода по умолчанию — `russian`, исходный — `english`; принимаются коды Steam и короткие алиасы (`ru`, `en`, `de`, …). `--lang` — синоним `--target-language`.

## Обзор команд

| Команда | Назначение |
|---|---|
| `discover` | найти Steam, библиотеки, игры и схемы |
| `info <schema>` | сведения о схеме (и список достижений с `--list`) |
| `validate <path>` | проверить бинарную схему и побайтовую пересборку |
| `extract <schema> -o OUT` | извлечь достижения в проект JSON / CSV / YAML |
| `export <project.json> -o OUT` | переконвертировать проект в CSV/JSON/YAML |
| `import <project.json> <file>` | импортировать переводы в проект (по стабильным ID) |
| `build <project.json> -o OUT.bin` | собрать изменённую схему в отдельный файл (оригинал не трогается) |
| `apply <schema> <translations> -o OUT.bin \| --install` | применить файл переводов к схеме за один шаг |
| `install <project.json>` | собрать и установить в схему с резервной копией, проверкой и откатом |
| `auto-install <project.json>` | автоматически: закрыть Steam → установить → запустить Steam (онлайн по умолчанию; `--offline` — автономный режим) → сторож схемы с повторным применением |
| `guard` | хранитель переводов: восстанавливает схемы при перезаписи, опционально форсирует офлайн; автозапуск Windows |
| `catalog-bundle <project.json> --out DIR` | собрать `translation.json` для общего каталога |
| `catalog-index <catalog_dir>` | проверить переводы и собрать `index.json` |
| `catalog-install [APP_ID]` | установить перевод из каталога или `--translation-file` (тихий режим `--quiet` для установщика) |
| `catalog-sync` | установить/обновить все доступные переводы каталога для установленных игр Steam за один запуск (компаньон) |
| `backups` | список резервных копий |
| `restore [backup_id] [--app-id ID]` | восстановить оригинал из копии |
| `diff <a.bin> <b.bin>` | семантическое сравнение двух схем |
| `languages` | справочник языковых кодов |
| `batch-extract` | пакетно извлечь переводы множества игр |
| `batch-build` | пакетно собрать схемы из папки проектов |

---

## `discover`

```
achloc discover [--steam PATH] [--all] [--json]
```

Показывает корни Steam, библиотеки, папки со схемами, число схем/игр. `--all` добавляет установленные игры, для которых схема достижений ещё не загружена Steam (в JSON у них `has_schema: false`). В JSON: `steam_roots`, `libraries`, `stats_dirs`, `schemas`, `installed_without_schema`, `games_with_achievement_schema`, `games[]` (`app_id`, `name`, `gamename`, `schema_path`, `schema_filename`, `installed`, `install_dir`, `library_path`, `has_schema`, `has_stats`, `likely_has_achievements`, `schema_size`, `source`).

```powershell
achloc discover
achloc discover --json | ConvertFrom-Json | Select-Object -ExpandProperty games | Where-Object installed
```

## `info`

```
achloc info <schema> [--list] [--steam PATH] [--json]
```

Сводка `SteamSchema.summary()`: `app_id`, `gamename`, `version`, `path`, `achievements`, `groups`, `stats_entries`, `languages`, `types_used`, `legacy_display_achievements`, `non_utf8_strings`, `warnings`, плюс `sha256`, `lossless_roundtrip` и `stats` проекта (по умолчанию язык перевода `russian`). С `--list` добавляется `items[]` с оригиналом и переводом по каждому элементу.

## `validate`

```
achloc validate <path> [--json]
```

Разбирает файл, извлекает модель и проверяет, что повторная сериализация совпадает с исходными байтами. `ok: false` и код 1 — файл не разобран или пересборка не без потерь. Предупреждения: нет завершающих `END`, нет записей статистики, legacy-поля.

## `extract`

```
achloc extract <schema> -o OUT [--format auto|json|csv|yaml] [--layout flat|wide]
                  [--target-language russian] [--source-language english] [--steam PATH] [--json]
```

- `OUT.json` — **проект** (`localization.project`), с существующими переводами целевого языка в поле `translation`.
- `OUT.csv` — плоская (`flat`, по умолчанию) или широкая (`wide`) таблица; кодировка UTF-8 с BOM.
- `OUT.yaml` / `.yml` — YAML-версия проекта.

Формат определяется по расширению (или `--format`). JSON-ответ: `schema`, `output`, `format`, `app_id`, `gamename`, `source_language`, `target_language`, `stats` (`items`, `achievements`, `groups`, `fields_total`, `fields_translated`, `fields_same_as_source`, `fields_untranslated`, `fields_unsupported`, `achievements_complete`, `achievements_partial`, `achievements_untranslated`, `achievements_changed`, `items_changed`).

## `export`

```
achloc export <project.json> -o OUT [--format auto|csv|json|yaml] [--layout flat|wide] [--json]
```

Конвертирует проект в нужный формат. Для CSV `--layout flat` — по строке на поле, `--layout wide` — по строке на достижение. Ответ: `output`, `format`, `layout`, `stats`.

## `import`

```
achloc import <project.json> <file> [--format auto|csv|json|yaml] [--force-language] [--dry-run] [--json]
```

Импортирует CSV/JSON/YAML в проект и (если `ok` и не `--dry-run`) сохраняет проект. Ответ:

```json
{
  "ok": true,
  "command": "import",
  "project": "...", "file": "...", "dry_run": false, "saved": true,
  "report": {
    "ok": true, "format": "csv-flat", "source": "...", "encoding": "utf-8-sig",
    "rows": 104, "edits": 104, "applied": 3, "unchanged": 100,
    "skipped_empty": 1, "skipped_missing": 0, "skipped_unsupported": 0,
    "duplicates_identical": 0,
    "unknown": [{"row": 42, "key": "...", "api_name": "...", "internal_id": "...", "field": "title", "reason": "unknown_id"}],
    "conflicts": [{"row": 7, "key": "...", "field": "title", "kept": "...", "ignored": "..."}],
    "original_mismatches": [{"row": 5, "key": "...", "field": "title", "expected": "...", "got": "..."}],
    "warnings": [], "errors": [], "applied_items": [{"key": "...", "field": "title", "old": "...", "new": "..."}]
  },
  "stats": { ... }
}
```

Правила сопоставления и обработки пустых значений/дубликатов/конфликтов — в [architecture.md](architecture.md#3-импорт-переводов-порядок-правил). Ошибки формата (файл пуст, нет колонки перевода и т. п.) возвращают `ok: false` с текстом в `error`.

## `build`

```
achloc build <project.json> -o OUT.bin [--original SCHEMA_OR_APPID] [--steam PATH]
               [--convert-legacy] [--json]
```

Исходная схема ищется так: `--original` → `schema_path` из проекта → файл `schema_file`/`UserGameStatsSchema_<app_id>.bin` рядом с проектом → Steam по App ID. Результат **никогда не записывается поверх исходной схемы** (для этого есть `install`); попытка указать `-o` равным оригиналу — ошибка.

Поток: `build_with_report()` → если `ok`, атомарная запись → перечитывание записанного файла (равенство байтов, разбор, число достижений). Ответ: `ok`, `project`, `original`, `output`, `size`, `identical_to_original`, `output_verification` (`bytes_equal`, `parses`, `sha256`, `achievements`, `app_id`), `report` (`changed`, `added`, `updated`, `unchanged`, `skipped_legacy`, `changes[]`, `verification`, `project_checks`, `warnings`, `errors`).

Если сборка не прошла проверку — `ok: false`, код 1, выходной файл не создаётся/не изменяется.

## `apply`

```
achloc apply <schema> <translations.csv|json|yaml> (-o OUT.bin | --install)
               [--format auto] [--target-language russian] [--source-language english]
               [--steam PATH] [--backup-dir DIR] [--convert-legacy] [--json]
```

Один шаг для автоматизации: прочитать схему → импортировать файл переводов (правила те же) → собрать. С `-o` — записать в отдельный файл (как `build`); с `--install` — установить в саму схему с резервной копией (как `install`). Указывать оба флага одновременно нельзя.

## `install`

```
achloc install <project.json> [--original SCHEMA] [--steam PATH] [--backup-dir DIR]
                 [--convert-legacy] [--json]
```

Собирает проект и устанавливает его в исходную схему: резервная копия → проверка неизменности файла → атомарная запись → перечитывание и проверка → откат при сбое. Ответ: `ok`, `project`, `original`, `build` (отчёт сборки), `install` (`ok`, `target_path`, `backup`, `installed_sha256`, `verification`, `restored_from_backup`, `steam_running`, `errors`, `warnings`).

Если на машине запущен `steam.exe`, в `warnings` добавляется предупреждение, а `steam_running: true`: работающий Steam не увидит правку до перезапуска, а при запуске в онлайн-режиме обновляет схемы достижений и может перезаписать файл оригиналом (см. [steam-cache.md](steam-cache.md)). Надёжный порядок: закрыть Steam → установить → запустить Steam в автономном режиме → запустить игру.

```powershell
achloc install portal2_ru.json --json
achloc install portal2_ru.json --original D:\work\UserGameStatsSchema_620.bin --backup-dir D:\backups
```

## `auto-install`

```
achloc auto-install <project.json> [--original SCHEMA] [--steam PATH] [--backup-dir DIR]
                       [--convert-legacy] [--no-relaunch] [--offline] [--guard-seconds 30]
                       [--shutdown-timeout 45] [--launch-timeout 30] [--reapply-attempts 3] [--json]
```

Полная автоматизация установки (подробно — [auto-install.md](auto-install.md)):

1. если Steam запущен — `steam.exe -shutdown` и ожидание выхода процесса (до `--shutdown-timeout`); если Steam не закрылся, установка **не начинается** и файл не изменяется;
2. установка перевода с резервной копией, атомарной записью и проверкой перечитыванием;
3. запуск Steam (отсоединённый процесс) и ожидание появления процесса до `--launch-timeout`. По умолчанию Steam запускается в обычном онлайн-режиме, а перевод защищает сторож. С `--offline` в `config\loginusers.vdf` выставляются `"WantsOfflineMode" "1"` и `"SkipOfflineModeWarning" "1"` (копия файла — в `<backup-dir>\steam-config\loginusers-<время>.vdf`), а Steam запускается с `-offlinemode`. Одного `-offlinemode` без `WantsOfflineMode=1` недостаточно — Steam стартует онлайн;
4. сторож: в течение `--guard-seconds` (по умолчанию 30) файл схемы сверяется по SHA-256; при перезаписи перевод применяется повторно (до `--reapply-attempts`, по умолчанию 3 раз), окно наблюдения продлевается;
5. `ok: true` и `final_state: "installed"` — только если в конце файл совпадает с установленным переводом; иначе `final_state: "overwritten"` и объяснение в `errors`.

Если перевод уже находится в схеме, запись не выполняется (`already_installed: true`, `install.skipped: "already_installed"`), но перезапуск Steam/сторож/офлайн-опция всё равно выполняются. С `--no-relaunch` Steam не запускается (с `--offline` автономный режим в `loginusers.vdf` всё равно включается — следующий ручной запуск Steam будет офлайн). С `--json` возвращается отчёт: `build`, `auto` (`was_running`, `steam_closed`, `offline`, `offline_preference`, `already_installed`, `install`, `relaunch`, `launch`, `steam_started`, `reapplied`, `guard_events`, `installed_sha256`, `final_sha256`, `final_state`, `steps`, `warnings`, `errors`). Успешная установка регистрируется в хранителе (`registered`). Код возврата 1, если сборка или автоустановка не удались. Ограничения — в [auto-install.md](auto-install.md) и [guard.md](guard.md).

```powershell
achloc auto-install examples\real\925950_here_comes_niko_ru\project_925950_ru.json
achloc auto-install portal2_ru.json --no-relaunch --guard-seconds 0 --json
```

### `catalog-sync` — компаньон/установщик «все переводы разом»

```
achloc catalog-sync [--lang russian] [--catalog-url URL] [--cache-dir DIR] [--refresh]
                      [--app-ids 925950,620] [--steam PATH] [--backup-dir DIR] [--convert-legacy]
                      [--dry-run] [--offline] [--no-relaunch] [--guard-autostart] [--quiet] [--json]
```

Берёт из каталога все переводы выбранного языка, для каждого App ID находит локальную схему
(`resolve_schema_path`), собирает её из оригинала (`build_from_translation`) и устанавливает с
резервной копией и проверкой. Steam при необходимости закрывается один раз, после установки
запускается (если не `--no-relaunch`); все успешные переводы регистрируются в хранителе, по желанию
добавляется автозапуск хранителя (`--guard-autostart`, `--guard-force-offline`).
`--dry-run` показывает, что было бы установлено, не меняя файлы; `--quiet` — тихий режим для
установщика; `--json` — отчёт (`results[]`: `app_id`, `status` — `installed`/`already_installed`/
`would_install`/`skipped`/`error`, `changed`, `backup_id`, `warnings`, `errors`; `registered[]`).
Если для игры нет загруженной схемы, она пропускается с предупреждением (не ошибка).

## `guard`

```
achloc guard [--once | --max-cycles N] [--interval 2] [--force-offline | --no-force-offline]
               [--store-root DIR] [--backup-dir DIR] [--steam PATH] [--json]
achloc guard --install-autostart [--force-offline] | --remove-autostart | --autostart-status
```

Хранитель переводов (подробно — [guard.md](guard.md)). Установленные переводы хранятся в
`%LOCALAPPDATA%\AchLocalizer\installed\<App ID>\`; `install`, `auto-install` и
`catalog-install` регистрируют их автоматически. По умолчанию (`--no-force-offline`) Steam остаётся
онлайн, а хранитель восстанавливает схемы при перезаписи; `--force-offline` при каждом закрытом
Steam выставляет `WantsOfflineMode=1` в `loginusers.vdf` (с копией файла). `--install-autostart`
прописывает хранитель в `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (для замороженной
сборки — `dist\AchLocalizer-Guard\AchLocalizer-Guard.exe`).

## `catalog-bundle`, `catalog-index`, `catalog-install`, `catalog-sync`

```
achloc catalog-bundle <project.json> --out DIR [--version 1.0.0] [--license CC-BY-4.0]
                        [--author NAME ...] [--updated-at ISO] [--game NAME] [--description TEXT] [--json]
achloc catalog-index <catalog_dir> [-o index.json] [--base-url URL] [--generated-at ISO] [--json]
achloc catalog-install [APP_ID] [--lang LANG] [--translation-file FILE]
                         [--catalog-url URL] [--cache-dir DIR] [--refresh]
                         [--original SCHEMA] [--steam PATH] [--backup-dir DIR] [--convert-legacy]
                         [-o OUT.bin] [--no-relaunch] [--offline]
                         [--guard-seconds 30] [--shutdown-timeout 45] [--launch-timeout 30]
                         [--reapply-attempts 3] [--guard-autostart] [--guard-force-offline]
                         [--quiet] [--json]
```

Общий каталог переводов v1 (подробно — [catalog.md](catalog.md)):

- `catalog-bundle` собирает `games/<appid>/<language>.json` из проекта редактора — только переведённые
  строки по стабильным ID, без оригинального текста и `.bin`;
- `catalog-index` валидирует все переводы и пишет `index.json` с SHA-256, размером и метаданными;
- `catalog-install` берёт перевод из `--translation-file` или каталога (кэш + проверка SHA-256),
  собирает схему из локального оригинала (`apply_translations`), устанавливает через автоустановку
  (по умолчанию Steam онлайн + сторож; `--offline` — автономный режим) и регистрирует в хранителе.
  `-o/--output` — только собрать `.bin` без установки. `--quiet` — тихий режим для установщика
  локализации: при успехе ничего не печатает, при ошибке пишет в stderr и возвращает 1.
  Адрес каталога по умолчанию — `https://achlocalizer.github.io/achlocalizer-catalog/v1/index.json`
  (или `ACHLOC_CATALOG_URL` / `--catalog-url`).

## `backups` и `restore`

```
achloc backups [--app-id ID] [--backup-dir DIR] [--json]
achloc restore [backup_id] [--app-id ID] [--backup-dir DIR] [--to PATH] [--json]
```

`backups` возвращает `backup_root` и `backups[]` (новые сверху): `backup_id`, `app_id`, `created`, `original_path`, `backup_path`, `schema_filename`, `sha256`, `size`, `installed_sha256`, `installed_at`, `restored_at`, `status`, `tool`, `tool_version`, `backup_file_exists`, а также диагностику текущего состояния файла по пути `original_path`: `current_file_sha256` и `current_file_state` — `installed` (файл совпадает с установленным переводом), `original` (совпадает с сохранённой копией оригинала — вероятно, Steam перезаписал схему), `changed` (что-то третье), `missing` (файла нет), `unknown`. В текстовом выводе это строка «файл сейчас: …».

`restore`:
- `backup_id` — конкретная копия;
- `--app-id ID` без `backup_id` — последняя копия для этого App ID;
- `--to PATH` — восстановить в другой файл (папка должна существовать).

Перед записью проверяются SHA-256 и разбор копии; после записи — перечитывание. Ответ: `ok`, `backup_id`, `target_path`, `sha256`, `verification`, `errors`.

## `diff`

```
achloc diff <a.bin> <b.bin> [--json]
```

Сравнивает извлечённые элементы (названия/описания по языкам) и сырое дерево. Ответ: `a`, `b` (`app_id`, `gamename`, `achievements`), `added[]`, `removed[]`, `changed[]` (`key`, `field`, `language`, `old`, `new`), `binary_equal`, `raw_diff_count`. Удобно для проверки собранного файла: должны быть только ожидаемые изменения целевого языка.

## `languages`

```
achloc languages [--json]
```

Справочник кодов (`code`, `native`, `russian`, `steam_api`, `note`): 29 языков Steam, включая `russian`, `ukrainian`, `tchinese` (в SAL они были исключены/отсутствовали), а также встречающиеся в схемах `sc_schinese` и `LATAM`. Справочник не ограничивает запись: можно использовать любой ключ языка.

## `batch-extract`

```
achloc batch-extract --out DIR (--all | --app-ids 620,440)
                      [--format json|csv|yaml] [--layout flat|wide]
                      [--target-language russian] [--source-language english] [--steam PATH] [--json]
```

- `--all` — все найденные схемы, у которых предположительно есть достижения (есть `stats`, `bits`, `display`);
- `--app-ids` — явный список.

Для каждой игры создаётся файл `DIR\<app_id>_<gamename>.<ext>`; схемы без достижений помечаются `"skipped": "no_achievements"`. В `DIR\batch_summary.json` пишется сводка (`results[]`: `app_id`, `name`, `schema`, `ok`, `stats`, `output`, `format`, `skipped`/`error`). Код 1, если хотя бы одна игра завершилась ошибкой. Для `--format yaml` нужен PyYAML.

## `batch-build`

```
achloc batch-build --projects DIR --out DIR [--original-dir DIR] [--steam PATH] [--convert-legacy] [--json]
```

Рекурсивно находит в `--projects` JSON-файлы проектов (пропуская `batch_summary.json`/`summary.json` и обычные JSON без `format: achlocievement-localization`/`items`+`app_id`), для каждого ищет оригинал: `--original-dir\<schema_file>` или `UserGameStatsSchema_<app_id>.bin`, `schema_path` проекта, файл рядом с проектом, затем Steam. Собирает и записывает `<out>\UserGameStatsSchema_<app_id>.bin`, перечитывает и проверяет. Сводка — `<out>\batch_summary.json`; `ok` итогового ответа истинно только если все проекты собраны (код 1 при любой ошибке, остальные проекты всё равно обрабатываются).

---

## Сквозной пример

```powershell
# Извлечь Portal 2 в проект и широкую CSV-таблицу
achloc extract 620 -o portal2_ru.json --json | ConvertFrom-Json | Select-Object app_id,stats
achloc export portal2_ru.json -o portal2_ru.csv --layout wide

# ... переводчик заполнил portal2_ru.csv ...
achloc import portal2_ru.json portal2_ru.csv --dry-run
achloc import portal2_ru.json portal2_ru.csv

# Собрать и посмотреть, что изменилось
achloc build portal2_ru.json -o portal2_ru.bin
achloc diff (achloc info 620 --json | ConvertFrom-Json).path portal2_ru.bin

# Установить (с резервной копией) и при необходимости откатить
achloc install portal2_ru.json
achloc backups --app-id 620
achloc restore --app-id 620
```

Пример JSON-ответа `build` (сокращённо):

```json
{
  "ok": true,
  "command": "build",
  "project": "C:\\work\\portal2_ru.json",
  "original": "c:\\program files (x86)\\steam\\appcache\\stats\\UserGameStatsSchema_620.bin",
  "output": "C:\\work\\portal2_ru.bin",
  "size": 1012345,
  "identical_to_original": false,
  "output_verification": {"path": "...", "bytes_equal": true, "sha256": "...", "parses": true, "achievements": 51, "app_id": "620"},
  "report": {
    "ok": true, "app_id": "620", "target_language": "russian", "source_language": "english",
    "changed": 3, "added": 1, "updated": 2, "unchanged": 101, "skipped_legacy": 0,
    "verification": {"ok": true, "errors": [], "expected_changes": 3, "verified_changes": 3, "untouched_entries_identical": true},
    "changes": [{"key": "ACH.WAKE_UP", "field": "title", "action": "updated", "old": "...", "new": "...", "language": "russian"}],
    "warnings": []
  }
}
```

## Переменные окружения

| Переменная | Действие |
|---|---|
| `ACHLOC_BACKUP_DIR` | папка резервных копий по умолчанию (аналог `--backup-dir`) |
| `STEAM_PATH` | дополнительный кандидат корня Steam при автоопределении |
| `QT_QPA_PLATFORM=offscreen` | запуск GUI без окна (используется в тестах) |
| `ACHLOC_TEST_FULL_CORPUS=1` | включает медленный тест по всем реальным схемам в `tests/test_real_corpus.py` |
| `STEAM_API_KEY` | ключ Steam Web API для загрузки иконок достижений в GUI (если не задан в «Настройках»); см. [artwork.md](artwork.md) |
| `STEAMGRIDDB_API_KEY` | токен SteamGridDB для загрузки недостающих обложек/hero/логотипов/значков в GUI (если не задан в «Настройках») |
| `ACHLOC_ARTWORK_DIR` | папка локального кэша обложек и иконок (по умолчанию `%LOCALAPPDATA%\AchLocalizer\artwork`) |

## Сборка exe

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
```

Скрипт (нужен `pip install pyinstaller`) собирает:

- `dist\achloc\achloc.exe` — консольный CLI (onedir, без PySide6);
- `dist\AchLocalizer\AchLocalizer.exe` — GUI (onedir, с иконкой `assets\icon.ico`, без консольного окна).

Обе сборки самодостаточны (не требуют установленного Python); папку `dist\<имя>` можно копировать целиком. Для CLI-сборки используется отдельная точка входа `scripts\cli_entry.py`, для GUI — `scripts\gui_entry.py`.

Проверенные сборки на машине разработки (PyInstaller 6.22.3):

| Сборка | Размер папки | Проверка |
|---|---|---|
| `dist\achloc\achloc.exe` | ~19 МБ | `--version`, `validate`, `extract`, `export` (YAML), `import` (YAML), `build`, `info 620`, `discover --json` — все команды отработали из frozen-сборки |
| `dist\AchLocalizer\AchLocalizer.exe` | ~116 МБ (Qt + Montserrat + QtSvg) | `--smoke-test <schema.bin>` (offscreen): загрузка Portal 2 (620) с локальными обложками/логотипом/значком и векторными иконками — код 0, повреждённой схемы — код 1; в `_internal\achlocalizer\assets` есть `icon.ico`, `ui\icons.svg`, `ui\*.png`, `fonts\Montserrat-*.ttf`; `Qt6Svg.dll` включён |

Диагностический режим GUI `--smoke-test [schema.bin]` создаёт окно, загружает схему (если указана), обрабатывает события и выходит без запуска цикла событий (код 0 — успех, 1 — схема не загрузилась). Удобен для проверки сборок в CI.
