# Архитектура

## 1. Модули

```
src/achlocalizer/
├─ core/
│  ├─ kv.py          разбор/сериализация бинарного KeyValues, модель KVFile/KVObject/KVEntry/KVValue,
│  │                 декодирование строк (UTF-8 → cp1252 → latin-1), семантический diff_kv()
│  ├─ schema.py      SteamSchema: извлечение достижений/групп/языковых слотов; apply_translations();
│  │                 validate_bytes(); diff_schemas()
│  ├─ backup.py      create_backup(), install_schema(), restore_backup(), list_backups(), atomic_write()
│  └─ languages.py   справочник языковых кодов Steam (не ограничивает запись)
├─ formats/
│  ├─ model.py       FieldEdit, TranslationPayload, ImportReport, TranslationFormatError
│  ├─ csvfmt.py      экспорт/импорт CSV: flat, wide и совместимый с SteamAchievementLocalizer (SAL)
│  ├─ jsonfmt.py     экспорт проекта в JSON, либеральный импорт JSON
│  ├─ yamlfmt.py     YAML (PyYAML или ruamel.yaml)
│  └─ __init__.py    detect_format(), load_translation_file(), export_document()
├─ localization/
│  └─ project.py     LocalizationProject, ProjectItem, FieldState; слияние импорта, проверка проекта
├─ steam/
│  ├─ discovery.py   поиск Steam (реестр/стандартные пути), libraryfolders.vdf, appmanifest_*.acf,
│  │                 appcache/stats, быстрый скан схем, resolve_schema_path()
│  ├─ artwork.py     обложки/hero/логотипы/значки из librarycache, локальный кэш artwork/,
│  │                 Steam Web API (GetSchemaForGame), SteamGridDB API v2, CDN Steam (хэш-иконки),
│  │                 иконки достижений
│  ├─ control.py     управление клиентом Steam: steam_executable, shutdown_steam (-shutdown),
│  │                 set_steam_offline_preference (loginusers.vdf: WantsOfflineMode=1, с бэкапом),
│  │                 launch_steam(offline=...) / launch_steam_offline (-offlinemode), wait_for_steam_started
│  ├─ autoinstall.py auto_install(): закрыть Steam → [--offline: включить офлайн в loginusers.vdf] →
│  │                 установить (backup.install_schema) → запустить Steam (онлайн по умолчанию) →
│  │                 сторож файла (guard_seconds) → повторное применение при перезаписи
│  └─ guard.py       хранитель переводов: установленные переводы в installed\<appid>, восстановление
│                    схем при перезаписи, опциональный форсированный офлайн, автозапуск HKCU Run
├─ catalog.py        общий каталог переводов v1: translation.json из проекта, валидация, index.json,
│                    CatalogClient (загрузка, кэш, проверка SHA-256), сборка из локальной схемы
├─ cli/
│  └─ main.py        argparse-команды achloc, вывод --json
├─ ui/
│  ├─ app.py         PySide6 MainWindow (темы проекта, HeaderCard, арт, фоновые загрузки, автоустановка)
│  ├─ icons.py       рендер векторных иконок из assets/ui/icons.svg (QSvgRenderer)
│  └─ settings.py    диалог настроек: ключи Steam Web API / SteamGridDB, папка кэша, хранитель
└─ assets/           icon.ico / icon.png, ui/icons.svg, ui/*.png (глифы QSS),
                     fonts/Montserrat-*.ttf (OFL)
```

Зависимости направлены строго вниз: `core` не знает ни о форматах, ни о Steam, ни о GUI; `formats` не знает о проекте и схеме (только преобразует файлы в `TranslationPayload` и обратно из объектов с `to_dict()`); `localization` связывает `core` и `formats`; `steam` только читает файловую систему; `cli` и `ui` — тонкие оболочки.

## 2. Модель данных

### `core.kv`

- `KVValue(type, raw, obj)` — скаляр хранит **сырые байты** значения (без завершающего NUL), объект — `KVObject`. `text` декодирует по правилам, `text = ...` кодирует в UTF-8; `set_text_keep_raw_if_equal()` не трогает raw, если текст совпал.
- `KVObject` — упорядоченный список `KVEntry(key: bytes, value: KVValue)`. Порядок и дубликаты ключей сохраняются; `find` возвращает первую запись, `find_all` — все.
- `KVFile(root_key, root, trailer)` — корневой ключ (App ID), корневой объект и завершающие байты (`b"\x08"` у файлов Steam или `b""`).
- `parse_kv_binary(data)` не копирует хвост файла при поиске NUL (используется `bytes.find` с границами) — разбор 1,9 МБ схемы занимает миллисекунды; ограничение глубины вложенности 256.
- `diff_kv(a, b)` — семантическое сравнение деревьев с учётом порядка и дубликатов; используется для верификации сборки и командой `diff`.

### `core.schema`

- `TextSlot` — один локализуемый слот: `kind` ∈ `map` (языковая карта), `legacy_string` (обычная строка), `missing`; методы `existing_text(lang)`, `source_text(src)`, `languages()`, `set_text(lang, text, *, source_language, allow_legacy_conversion)`.
  - `set_text` возвращает действие: `unchanged` (пустой текст или тот же текст), `updated`, `replaced` (нестроковое значение заменено строкой), `added` (новый язык), `converted` (legacy-строка превращена в карту). Пустой текст проверяется **первым** — до legacy-логики, поэтому «пусто = не менять» всегда.
- `Achievement(key, api_name, stat_id, bit_id, title, desc, hidden, icon, icon_gray)`, `GroupName(key, group_id, title)`.
- `SteamSchema(kv, path, app_id)` — извлекает элементы, `summary()`, `languages()`, `non_utf8_strings()`, `types_used()`, `warnings`.
- `apply_translations(original_bytes, translations, target_language, source_language, allow_legacy_conversion)` → `BuildResult`: `data` (только при успехе), `changes` (по каждому полю), `verification` (`ok`, `errors`, `diffs`, `expected_changes`, `verified_changes`), `unknown_keys`, `warnings`, `identical_to_original`.

### `localization.project`

- `FieldState(original, translation, existing, legacy)`:
  - `status`: `untranslated` | `same_as_source` | `translated` | `unsupported` (legacy);
  - `changed` = `translation != existing` (для legacy всегда False);
  - `existing` — текст целевого языка, который был в схеме на момент извлечения; именно он позволяет показывать «изменено» и не путать перевод с оригиналом.
- `ProjectItem`: `key`, `kind` (`achievement`/`group`), `api_name`, `internal_id`, `stat_id`, `bit_id`, `hidden`, `icon`, `icon_gray`, `title`, `desc` (у групп `None`).
- `LocalizationProject`: `app_id`, `gamename`, `source_language`, `target_language`, `items`, `schema_path` (подсказка), `schema_filename`, `schema_sha256`, `schema_size`, `version`.
  - `from_schema()` / `from_schema_bytes()` — извлечение проекта; перевод инициализируется существующим текстом целевого языка.
  - `to_dict()` / `from_dict()` / `save()` / `load()` — JSON-формат проекта (`format: "achlocievement-localization"`, `format_version: 1`).
  - `check_against_schema(original_bytes)` — сверка SHA-256, App ID, ключей (чего нет в схеме / чего нет в проекте) и оригинальных текстов.
  - `build_with_report(original_bytes, allow_legacy_conversion)` → `(BuildResult, отчёт)`; добавляет к отчёту `project_checks` и предупреждения о расхождениях.
  - `import_file(path, fmt="auto", allow_language_mismatch=False, dry_run=False)` → `ImportReport`.

## 3. Импорт переводов: порядок правил

Каждый файл сначала преобразуется в `TranslationPayload` (формат-специфичный загрузчик), затем `merge_payload()` применяет его к проекту:

1. **Проверка файла целиком.**
   - `app_id` в файле задан и не совпадает с проектом → `ok=False`, ошибка, проект не изменяется;
   - `target_language` задан и не совпадает с языком проекта → ошибка (обойти: `--force-language` / `allow_language_mismatch=True`, тогда предупреждение);
   - `source_language` отличается → предупреждение (сопоставление всё равно по ID).
2. **Сопоставление строки.** `resolve(key, internal_id, api_name)`:
   - ищет кандидатов по `key` (точное совпадение с ключом проекта), по `internal_id` (`stats/0/bits/1`, `groups/1`), по уникальному `api_name` (и его варианту без суффикса `_opis`);
   - если разные идентификаторы указывают на **разные** элементы → строка отклоняется (`conflicting_ids`), чтобы не записать перевод не туда;
   - ничего не найдено → `unknown` (с причиной `unknown_id`, `ambiguous_api_name`), строка пропускается.
3. **Пустота.** `translation is None` (колонки/поля нет) → `skipped_missing`; пустая или пробельная строка → `skipped_empty`. Пустой перевод никогда не затирает существующий и не удаляет текст из схемы. Пустые ячейки неприменимых колонок (например, описание в строке группы широкой таблицы) просто игнорируются.
4. **Поле.** Неизвестное имя поля или поле, которого нет у элемента (описание у группы) при непустом переводе → `unknown` с причиной `field_not_found` + `skipped_unsupported`.
5. **Legacy.** Поле-строка (не карта) → `skipped_unsupported`, предупреждение (один раз на элемент).
6. **Оригинал.** Если в строке есть `original` и он не совпадает с оригиналом в проекте → запись в `original_mismatches`; перевод всё равно применяется (ID стабильнее текста).
7. **Дубликаты и конфликты.** Для пары (элемент, поле):
   - одинаковое значение повторно → `duplicates += 1`, ничего не меняется;
   - другое непустое значение → запись в `conflicts` (`kept` — первое непустое, `ignored` — последующее), применяется первое.
8. **Применение.** Если значение равно текущему переводу проекта → `unchanged`, иначе `translation` обновляется, `applied += 1`, запись в `applied_items`.

Все счётчики и списки попадают в `ImportReport.to_dict()`; CLI и GUI показывают их пользователю.

### Загрузчики форматов

- **CSV** (`csvfmt.py`):
  - декодирование: BOM UTF-8 → utf-8 → cp1251 → cp1252 → latin-1; UTF-16 с BOM;
  - разделитель подбирается по первой строке среди `, ; tab |` (по числу колонок);
  - заголовки нормализуются (нижний регистр, пробелы/дефисы → `_`), колонки ищутся по именам и синонимам: `key`/`id`/`stable_id`, `api_name`/`api`/`name`, `internal_id`/`path`, `field`/`поле`, `translation`/`перевод`/`<язык>`/`<алиас языка>`, `original`/`source`/`english`/`<исходный язык>`, `app_id`, `target_language`, `source_language`, `status`, `changed`;
  - **flat** определяется по наличию колонки `field`; **wide** — по колонкам `title_*`/`description_*`, либо (если нет `translation` и `field`) по простым `title`/`description`/`desc` как колонкам перевода; **SAL** — иначе, при наличии `translation` или колонки целевого языка; в SAL-режиме ключ с суффиксом `_opis` означает описание;
  - короткие строки дополняются пустыми ячейками; строки без идентификатора считаются по счётчику и дают предупреждение; несколько App ID/языков в файле → предупреждение и берётся первый (язык — меньший в алфавитном порядке).
- **JSON** (`jsonfmt.py`): принимает родной документ проекта (`items` списком), `achievements`, `translations` (списком или словарём), простые отображения `{"API": "текст"}` и `{"API": {"title": …, "description": …}}`, список плоских правок `[{"key", "field", "translation"}]`. В полях перевода понимает `translation` / `target` / `text`, оригинал — `original` / `source`; строка вместо объекта поля = перевод.
- **YAML** (`yamlfmt.py`): то же дерево, что и JSON; `safe_load`/`safe_dump` с `allow_unicode=True`; при отсутствии PyYAML/YAML-модуля — понятная ошибка.

## 4. Резервное копирование, установка, восстановление

Каталог по умолчанию: `%LOCALAPPDATA%\AchLocalizer\backups` (переопределяется `--backup-dir` или переменной `ACHLOC_BACKUP_DIR`).

```
backups/
  999001/
    999001-20261218-141500-a1b2c3/
      UserGameStatsSchema_999001.bin    точная копия оригинала
      manifest.json                     backup_id, app_id, created, original_path, backup_path,
                                        sha256, size, schema_filename, installed_sha256, installed_at,
                                        restored_at, status, tool, tool_version
```

`install_schema(built_bytes, target_path, app_id, backup_root)`:

1. читает целевой файл; отказ, если файл отсутствует, совпадает с `built_bytes` побайтово, не разбирается как KeyValues или App ID собранной схемы (по корневому ключу) не совпадает с ожидаемым;
2. создаёт резервную копию (`create_backup`), читает её с диска и сверяет SHA-256; при ошибке записи копии каталог копии удаляется;
3. перечитывает целевой файл и сверяет его SHA-256 с хэшем только что сохранённой копии — если файл изменился (например, Steam), установка отменяется без записи;
4. `atomic_write`: временный файл в той же папке, `fsync`, `os.replace`;
5. `_verify_installed`: перечитывает файл, проверяет равенство байтов, SHA-256, разбор, App ID (по имени файла/корневому ключу), число достижений;
6. при неудаче — автоматический откат: оригинал записывается обратно атомарно, проверяется хэш; статус копии `rolled_back`;
7. при успехе manifest обновляется (`installed_sha256`, `installed_at`, `status="installed"`), в отчёт добавляется предупреждение о возможной перезаписи кэша Steam.

`restore_backup(record | backup_id, target_path=None, backup_root=None)`: находит копию (или последнюю по `--app-id`), проверяет наличие файла копии, её SHA-256 и разбор, атомарно пишет в `original_path` (или `--to`), перечитывает и проверяет; обновляет manifest (`restored_at`, `status="restored"`). Повреждённая копия или отсутствующая папка назначения → отказ без изменения целевого файла.

## 5. Steam discovery

- `find_steam_roots()`: явные пути (`--steam`/`steam_roots`) → `STEAM_PATH` → реестр (`HKCU\Software\Valve\Steam\SteamPath`, `SteamExe`, `HKLM\...\Valve\Steam\InstallPath`) → стандартные пути (`Program Files (x86)\Steam`, `Program Files\Steam`, `C:\Steam`, `D:..H:\Steam`). Предпочтение полным корням (есть `steam.exe`, `appcache` или `steamapps\libraryfolders.vdf`); папки-библиотеки используются только если настоящий корень не найден. Без Windows-реестра (не Windows) — стандартные Unix-пути.
- `get_libraries()`: корень + пути из `steamapps\libraryfolders.vdf` (современный формат `"0" { "path" ... }` и старый `"1" "D:\\..."`); свой токенизатор/парсер VDF поддерживает комментарии, кавычки и экранирование.
- `installed_manifests()`: `steamapps\appmanifest_*.acf` → имя игры, `installdir`, `StateFlags`, библиотека.
- `schema_files()`: `UserGameStatsSchema_<digits>.bin` в `appcache\stats` корня и (если есть) в библиотеках.
- `scan()`: для каждой схемы — быстрый скан без полного разбора (`gamename` по маркеру `\x01gamename\x00`, наличие `stats`/`bits`/`display`, размер). Имя: из `appmanifest` (если установлена) → `gamename` схемы → `App <id>`. Игры без схемы добавляются в конец списка только с `include_without_schema=True` (GUI показывает их серыми). Список кэшируется; `rescan=True` перечитывает.
- `resolve_schema_path(spec, discovery)`: существующий файл → путь; число → поиск по App ID; если игра установлена, но схема не загружена Steam — понятная ошибка.

## 6. CLI

`cli/main.py` — один argparse с подкомандами; каждая команда возвращает `dict` и печатает либо текст, либо JSON (`--json`). Исключения (`CliError`, `TranslationFormatError`, `BackupError`, `KVParseError`, `SteamNotFoundError`, `FileNotFoundError`, `ValueError`, `OSError`) перехватываются в `main()` и превращаются в `{"ok": false, "error": "..."}` с кодом возврата 1. `apply`/`build` физически не позволяют записать результат поверх исходной схемы — только `install`/`apply --install` (с резервной копией). Команды и параметры — в [cli.md](cli.md).

## 7. GUI

`ui/app.py` — `MainWindow(QMainWindow)` на PySide6, без потоковой обработки (операции быстрые: разбор схемы — миллисекунды, скан 1254 схем — доли секунды). Оформление следует дизайн-системе проекта.

### Дизайн-система AchLocalizer в приложении

- **Токены** (`LIGHT` / `DARK` в `ui/app.py`) повторяют палитру сайта: `primary #26A66B`, `surface #F1F3F5`, `ink #121417`, `ink-strong #0B0C0F`, `white #FFFFFF`, нейтральная и цветовые шкалы (`green-50/100/300/700/900`, `yellow-100/900`, `red-100/900`, `blue-100/900`). Белый текст на `#26A66B` даёт всего 3.11:1, поэтому залитые кнопки действий используют `brand_action #187148` (около 6:1 с белым) — как требует раздел контраста DESIGN.md; `#26A66B` остаётся для фокуса и акцентов.
- **Две темы.** Светлая (по умолчанию) и тёмная; переключатель — пункт «Тёмная тема» / «Светлая тема» в панели действий (иконка `moon` / `sun`), выбор хранится в `QSettings("AchLocalizer", "AchLocalizer")`. Смена темы перегенерирует QSS, цвета ячеек, иконки и тени, сохраняя проект, правки и выбранную строку.
- **Типографика.** Montserrat (Regular/Medium/SemiBold/Bold, SIL OFL) вложена в `assets/fonts/` и регистрируется через `QFontDatabase.addApplicationFont` (`ensure_fonts()`), поэтому шрифт одинаков на любой машине и в PyInstaller-сборке. Размеры по сетке: 12 / 14 / 16 / 20 / 24 px; заголовки 700, подписи 500–600, основной текст 400.
- **Формы и глубина.** Радиусы: 8 px — поля и чипы, 12 px — кнопки, 16 px — плавающая панель действий, 24 px — крупные карточки (игры, шапка, таблица, карточка достижения). Глубина — мягкой тенью (`QGraphicsDropShadowEffect`) и разницей тона поверхностей, без декоративных рамок; разделители — только функциональные (между группами кнопок).
- **Статусы.** Цвет — это фон плашки/ячейки с нейтральным контрастным текстом (ink на светлой теме, белый на тёмной), а не цветной текст или точка: «переведено» — зелёная плашка, «частично»/«не переведено» — жёлтая/красная, «изменено» — синяя, legacy — нейтральная; текст статуса и подсказки остаются главным признаком.
- **Векторные иконки** (`ui/icons.py` + `assets/ui/icons.svg`): SVG-спрайт в стиле `ui-icons.svg` сайта (24×24, `stroke = currentColor`); символы `file-open`, `folder-open`, `folder`, `save`, `save-plus`, `upload`, `inbox`, `package`, `install`, `rotate`, `refresh`, `moon`, `sun`, `info`, `search`, `check`, `settings`, `gamepad`, `award` рендерятся `QSvgRenderer` в 1x/2x-пиксмапы и перекрашиваются под токены темы. Ими обозначены все пункты панели действий, кнопки левой панели, ссылка «О программе» и поля поиска.
- **Компоновка.** Сверху — плавающая белая карточка-меню (как меню сайта: текст + иконки, цель 44 px, активный пункт — зелёная плашка), под ней три зоны: карточка «Игры» (список, поиск, «Открыть .bin…», «Обновить»); тёмная ink-шапка с названием игры, App ID, путём и селекторами языков; строка фильтров (поиск, «Только непереведённые», «Только изменённые», счётчик-чип). Внизу — таблица и карточка достижения. «О программе» — ссылка в строке состояния.

### Логика интерфейса

- Слева — список игр (`QListWidget`) с фильтром. Скан Steam отложен через `QTimer.singleShot(0, ...)`, чтобы окно сразу отрисовалось.
- Таблица (`QTableWidget`, 6 колонок, двухстрочные заголовки): `ID (API)`, `Оригинал · название`, `Перевод · название`, `Оригинал · описание`, `Перевод · описание`, `Статус`. Редактируются только колонки перевода (2 и 4); цвета ячеек задаются через `BackgroundRole` (QSS не переопределяет фон элементов, поэтому цвета видны), выделенная строка — светло-зелёная/тёмно-зелёная. Ширина колонок пересчитывается пропорционально весам при изменении размера окна. Пустой перевод подсвечен, изменённые — зелёным, legacy — серым и без флага редактирования.
- `itemChanged` → обновление `FieldState` проекта, статуса строки, статистики, карточки, фильтров, заголовка окна (маркер `●`).
- Справа — карточка выбранного достижения: перевод/оригинал крупно, ID, путь, API-имя, скрытость, оригинал и перевод по секциям (заголовок перевода — акцентным зелёным), статус-плашка.
- Диалоговые действия показывают понятные сообщения; установка запрашивает подтверждение, предупреждает о запущенном Steam и о файле вне `appcache\stats`, а после успеха показывает порядок действий для Steam (автономный режим, см. `docs/steam-cache.md`). Список резервных копий показывает, что лежит в файле сейчас (`installed`/`original`/`changed`).
- **Арт и иконки.** `HeaderCard` (кастомный `paintEvent`) рисует фон шапки: hero-картинку (или обложку, если hero нет) с cover-кропом, скруглением 24 px и затемняющей накладкой, либо сплошной ink-цвет. Слева в шапке — миниатюра обложки и логотип игры (если логотип есть, он заменяет текстовый заголовок, а App ID и путь остаются в подзаголовке). В списке игр — значки 28 px (реальные из `librarycache`/кэша, иначе вектор `gamepad`). В карточке достижения — иконка 64×64 со скруглением (или векторная медаль `award`), в колонке ID таблицы — иконка 22×22. Источники и порядок поиска — в [artwork.md](artwork.md).
- **Фоновые загрузки.** Сетевые провайдеры запускаются по ключу (введён в «Настройках» или задан переменной окружения): Steam Web API — для иконок достижений любых схем, SteamGridDB — для недостающих hero/логотипа/значка/обложки. Если ключ Web API не задан, но включён флажок «Без ключа: скачивать иконки достижений с CDN Steam» (по умолчанию включён, `direct_cdn_icons` в QSettings), иконки достижений современных схем (где `icon` — имя файла-хэша `<40hex>.jpg`) скачиваются напрямую с `cdn.cloudflare.steamstatic.com`; для старых схем запрос к CDN не выполняется. Рабочие потоки (`threading.Thread`, daemon) не трогают виджеты: они вызывают `steam/artwork.py` (`fetch_steam_schema_icons`, `fetch_steamgriddb_art`, `download_achievement_icon`, `download_direct_cdn_icon`) и передают результат через Qt-сигналы `ArtworkSignals` (`art_ready`, `icons_meta_ready`, `icon_ready`, `error`) с номером поколения `seq`; устаревшие ответы при смене игры игнорируются. Иконки достижений скачиваются в `artwork/<App ID>/achievements/` (до 240 за пакет, остальные — по выбору строки); локальные и закэшированные иконки показываются сразу.
- **Автоустановка.** Кнопка «Установить в Steam…» предлагает автоматический режим («Установить и перезапустить Steam» / «Установить и запустить Steam») или «Только установить». Автоматический режим вызывает `MainWindow.auto_install_current(offline=...)` → `steam.autoinstall.auto_install()` (закрытие Steam, установка с бэкапом, запуск онлайн по умолчанию или с `WantsOfflineMode=1`/`-offlinemode` при флажке автономного режима, сторож 30 с с повторным применением) в модальном `QProgressDialog`; по успеху вызывается `_adopt_installed_schema()`, который перечитывает установленную схему и обновляет baseline проекта (сбрасывает «изменено», сохраняет проект). CLI-аналог — команда `auto-install` (см. [auto-install.md](auto-install.md)).
- **Настройки.** Ссылки «Настройки» и «О программе» — в строке состояния. `SettingsDialog` (`ui/settings.py`) редактирует ключи `steam_api_key` и `steamgriddb_api_key` (хранятся в `QSettings`; если параметр не задан в конструкторе `MainWindow`, берётся значение из `QSettings`, иначе из переменных `STEAM_API_KEY` / `STEAMGRIDDB_API_KEY`), флажок `direct_cdn_icons` (иконки достижений с CDN Steam без ключа, по умолчанию включён) и показывает путь к кэшу `artwork/`. После сохранения настроек арт перезагружается в фоне.
- Для тестируемости диалоги отделены от логики: `load_schema()`, `save_project_to()`, `export_to()`, `import_from()`, `build_current()`, `build_to_path()`, `install_current()`, `set_theme()` работают без модальных окон; offscreen-тесты (`QT_QPA_PLATFORM=offscreen`) вызывают именно их, а `--smoke-test [schema.bin]` проверяет запуск и загрузку схемы без цикла событий. В тестах `MainWindow` создаётся с `steam_api_key=""`, `sgdb_api_key=""`, чтобы исключить сеть.

## 8. Обработка ошибок и границы доверия

- Любой пользовательский файл (схема, проект, CSV) может быть повреждён: ошибки разбора перехватываются и показываются, приложение не падает и не пишет «наполовину».
- Все записи файлов (проект, экспорт, собранный `.bin`, установка, восстановление) идут через временный файл + `os.replace`; при сбое временный файл удаляется.
- Оригинальные файлы Steam изменяются только явными командами `install` / `apply --install` или кнопкой «Установить в Steam…» после подтверждения и всегда после создания резервной копии.
- Нет сетевых обращений, телеметрии, обращений к AI-сервисам или Weblate; внешние зависимости — только PySide6, PyYAML (и pytest/Pillow/PyInstaller для разработки и сборки).
- `core/processes.py` — безопасная (никогда не бросающая исключений) проверка запущенных процессов (`tasklist` в Windows, `pgrep` в POSIX); используется только для предупреждения о запущенном Steam и поля `steam_running` в отчёте установки.
