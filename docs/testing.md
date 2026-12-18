# Тестирование

## Как запускать

```powershell
cd achlocalizer
python -m pytest

# медленный прогон по всем реальным схемам Steam (нужен установленный Steam)
$env:ACHLOC_TEST_FULL_CORPUS = "1"
python -m pytest tests/test_real_corpus.py -s

# то же без pytest (только чтение, ничего не пишет)
python scripts/verify_corpus.py
```

Зависимости для тестов: `pytest` (PySide6 и PyYAML уже нужны для работы). GUI-тесты выставляют `QT_QPA_PLATFORM=offscreen` до импорта PySide6 и не требуют видимого окна.

## Состав набора

| Файл | Тестов | Что проверяет |
|---|---|---|
| `tests/test_kv.py` | 11 | все 8 типов KeyValues (включая `WIDESTRING`, `UINT64`, `COLOR`, `POINTER`, `FLOAT32`), побайтовая сериализация, порядок и дубликаты ключей, строки >5000 байт и юникод, cp1252-fallback с сохранением сырых байт, ошибки разбора с позицией, необязательный завершающий `END`, запрет NUL, `diff_kv` |
| `tests/test_schema.py` | 15 | извлечение достижений/групп/языков, `token` не язык, legacy-детект и преобразование по флагу, сборка с добавлением языка, обновлением, заменой «мусорного» INT32, пустой перевод = без изменений и побайтовая идентичность, неизменность остальных языков/статистики/неизвестных полей, сохранение cp1252 и WIDESTRING, спецсимволы (ё/Ё, «», тире, эмодзи, переносы, длинный текст), `_verify` отклоняет неожиданные изменения и неверный текст, `validate_bytes`, `diff_schemas` |
| `tests/test_formats_project.py` | 28 | проект: статусы, `changed`, JSON save/load, простые отображения; CSV flat/wide: заголовки, экспорт, round-trip без изменений, полный перевод с переставленными строками и дубликатами; пустые переводы не затирают существующие; сопоставление по `internal_id`/`api_name`; конфликт ID; дубликаты и конфликты значений; расхождение оригинала; несовпадение App ID/языка и `--force-language`; dry-run; legacy; cp1251 + `;` + русские заголовки; переставленные колонки/лишние колонки/короткие строки; SAL translation-friendly с `_opis` и полная таблица SAL с `russian`; ошибки CSV; сторонняя широкая таблица `Key,Title,Description`; JSON (проект, простые отображения, список правок, словарь `items`); ошибки JSON/YAML; YAML round-trip и простые отображения |
| `tests/test_build_roundtrip.py` | 6 | `BIN → внутреннее → BIN` побайтово; полный сценарий `BIN → CSV → перевод → CSV → BIN` (правки, пустые ячейки, удалённые строки, неизвестный ID, конфликт, перестановка) с независимым перечитыванием каждого изменённого поля, проверкой всех остальных полей и языков, `diff_kv` только по 6 ожидаемым путям, повторной сборкой (идемпотентность) и импортом из собранного файла; добавление языка с нуля (russian и turkish); реальные схемы на временных копиях: Portal 2 (620) — round-trip и правка 4 полей, 8850 — сохранение cp1252-строки, 480 — legacy только для чтения |
| `tests/test_artwork.py` | 9 | `steam/artwork.py` без реальной сети (HTTP-функции подменяются): поиск обложки/hero/логотипа/значка игры в `librarycache` (корень и hash-подпапки), слияние локального кэша Steam и кэша `artwork/`, поиск иконок достижений по API-имени/имени файла из схемы/карте URL, скачивание и кэширование иконок, `fetch_steam_schema_icons` (карта URL, сохранение без ключа, пакетное скачивание, ошибки 403/сети/пустого ответа), `fetch_steamgriddb_art` (заголовок Bearer, выбор статичного/официального ассета, расширения png/webp/jpg, частичные ошибки, 401, пустой список), `clear_artwork_cache`; CDN Steam без ключа: `is_hash_icon_file`, `direct_cdn_icon_url`, `download_direct_cdn_icon` (хэш-имена vs смысловые имена, кэш без повторного запроса, подстановка в `achievement_icon_for`) |
| `tests/test_autoinstall.py` | 23 | `steam/control.py` и `steam/autoinstall.py` на копиях схем с подменёнными функциями управления Steam: определение корня Steam из пути, `steam_executable`, `shutdown_steam` (не запущен / успешное закрытие `-shutdown` / таймаут / нет exe / ошибка команды), `launch_steam_offline` (`-offlinemode`, отсоединённый запуск, ошибки), `wait_for_steam_started`; `auto_install`: Steam не запущен → установка → запуск → сторож; Steam запущен → закрытие → установка → перезапуск; перезапись файла после запуска → повторное применение и продление наблюдения; отказ при незакрытом Steam (файл не тронут, копий нет); `--no-relaunch`; исчерпание `reapply_attempts` → `ok: false`, `final_state: overwritten`; ошибка установки → Steam не запускается; ошибка запуска Steam → предупреждение, перевод остаётся; отсутствующий файл; `set_steam_offline_preference`: span-aware VDF-парсер, выбор аккаунта по `MostRecent=1` или явному `account`, неоднозначность — отказ без изменений, правка только выбранного аккаунта (второй аккаунт байт-в-байт), сохранение CRLF и бэкап, проверка повторным разбором, `restore_loginusers_backup`, ошибки (нет файла/несколько аккаунтов); предупреждение, если офлайн-режим не удалось включить; онлайн-режим по умолчанию (без правки loginusers), `--offline` включает офлайн-настройку, уже установленный перевод не переписывается, но перезапуск/сторож выполняются, повторное применение при перезаписи уже установленного перевода, `--no-relaunch` |
| `tests/test_backup.py` | 12 | создание копии и manifest, установка с проверкой и восстановлением, отказы (идентичные байты, мусор, чужой App ID, невалидная цель, отсутствующий файл), отмена при изменении файла после копирования, автооткат при сбое проверки, восстановление из повреждённой копии, несуществующая папка назначения, восстановление в другой путь, атомарная запись; предупреждение о запущенном Steam (`steam_running`), диагностика `current_file_state` (`installed`/`original`/`changed`/`missing`, включая распознавание оригинала по более ранней копии в `annotate_current_file_states`), парсинг `tasklist`/`pgrep` без исключений |
| `tests/test_cli.py` | 8 | сквозной сценарий CLI: `validate`, `info`, `extract`, `export` (csv/wide/yaml), `import` (dry-run и сохранение), `build`, отказ перезаписи оригинала, `apply` (эквивалентность байтов с `build`), `diff`, `install`, `backups`, `restore`; `apply --install`; `auto-install` (флаги, проброс `relaunch/guard_seconds/shutdown_timeout/launch_timeout/reapply_attempts`, текстовый вывод и JSON, код 1 при `ok: false`); машиночитаемые ошибки; `discover`/`batch-extract`/`batch-build` на фейковом Steam-дереве (включая пропуск схем без достижений и частичный сбой пакета); реальный Steam: `discover`, `info 620`, `extract 620`, `apply` копии 620, `batch-extract --app-ids 620`; `guard` (цикл, `--force-offline`/`--no-force-offline`, `--install-autostart`/`--autostart-status`/`--remove-autostart`, ошибки); вывод с legacy-кодировкой `cp1252` не падает (UTF-8 stdio) |
| `tests/test_catalog.py` | 15 | `catalog.py`: валидация `translation.json` (формат, App ID, язык, SHA-256, entries, NUL, авторы), сборка из проекта (только переводы, без оригинального текста), сборка схемы из перевода без потерь, чужой App ID, неизвестные ключи, запись/чтение файла; `index.json` (SHA-256, размер, сортировка, ошибки папок/файлов), `CatalogClient` с подменённым HTTP (загрузка, кэш индекса и переводов, проверка SHA-256, fallback на кэш при недоступности сети, ошибки); CLI `catalog-bundle`, `catalog-index`, `catalog-install` (локальный файл, `-o`, `--quiet`, регистрация в хранителе, каталог через `file://`, несовпадение App ID, неизвестный App ID) |
| `tests/test_guard.py` | 15 | `steam/guard.py`: регистрация/список/удаление установленных переводов, восстановление перезаписанной схемы, поиск переехавшей схемы по Steam-корню, форсированный офлайн только при закрытом Steam, режим онлайн не трогает `loginusers.vdf`, несколько переводов и повреждённое хранилище, логирование, циклы/`KeyboardInterrupt`/аргументы `main`, автозапуск; защита от устаревших схем: новое/удалённое/изменённое достижение, версия, статистика, группы, пауза, `proposed.bin`/`apply_transfer`, нечитаемый файл, CLI `guard --apply-transfer` и `--restore-loginusers` |
| `tests/test_weblate.py` | 7 | Weblate Gettext PO: стабильные msgctxt, экспорт/импорт, перестановка строк, частичные переводы, пустой msgstr не стирает, неизвестные ID, расхождение исходника, App ID/язык, группы, несколько языков, CLI `weblate-export`/`weblate-import`, API pull/push с мок-HTTP и токеном из окружения |
| `tests/test_steam_discovery.py` | 6 | парсер VDF (современный/старый формат, экранирование, комментарии), `appmanifest`, `quick_gamename`, фейковое дерево Steam (реестр не используется, явный корень): библиотеки, приоритет имён из manifest, игры без схемы, `summary`, `resolve_schema_path` и ошибки, `find_steam_roots`; дымовой тест на реальном Steam |
| `tests/test_ui_smoke.py` | 11 | offscreen GUI: загрузка синтетической схемы, цвета/флаги ячеек, карточка, инлайн-правка, поиск, фильтры, статистика, заголовок с `●`, сохранение, экспорт, импорт (включая dry-run и пустую ячейку), сборка в файл и отказ перезаписи оригинала, ошибка открытия; фейковый Steam: список игр, выбор игры, смена языка; legacy только для чтения; открытие проекта из файла и сборка; переключение светлой/тёмной темы проекта с сохранением проекта, правок, выделения и цветов ячеек; наличие и отрисовка всех векторных иконок SVG-спрайта; локальные обложка/hero/логотип/значок игры и иконки достижений в списке, шапке, таблице и карточке (включая заглушки и сохранение при смене темы), диалог настроек; `auto_install_current` (передача параметров, перечитывание установленной схемы, сброс отметки «изменено», путь ошибки без порчи проекта); запуск `python -m achlocalizer --smoke-test` в подпроцессе (корректная схема → 0, битая → 1); GUI-публикация в каталог (`publish_to_catalog`: файл `games/<appid>/<lang>.json`, `index.json`, SHA-256, ошибка при битом каталоге) и диалог публикации; импорт текущей локализации из схемы Steam и `translation.json` каталога (App ID/язык, идемпотентность, неизвестные ID, отказ для project.json и чужого языка) |
| `tests/test_real_corpus.py` | 2 | `test_validate_bytes_on_a_few_real_schemas` (620, 440, 8850, 480, 570) и опциональный полный прогон `test_every_real_schema_roundtrips_losslessly_and_parses` (1254 файла, включается `ACHLOC_TEST_FULL_CORPUS=1`) |

Итого: **168 тестов** (167 быстрых + 1 опциональный медленный).

## Результаты на машине разработки

Дата: 2026-12-18. Окружение: Windows, Python 3.12.10, PySide6 6.12.1, PyYAML 6.0.5, pytest 9.2.0; установленный Steam с 1254 схемами в `appcache\stats`.

```
python -m pytest
167 passed, 1 skipped in ~11s

$env:ACHLOC_TEST_FULL_CORPUS = "1"; python -m pytest tests/test_real_corpus.py -s
corpus: 1254 files, 100802 achievements, 28 groups, 1 non-UTF-8 strings, 3 legacy achievements, 11.54 s
2 passed in 12.06s
```

Полный прогон `python scripts/verify_corpus.py`:

```
Проверено файлов схем: 1254
Побайтовая пересборка совпала: 1254 / 1254
С достижениями: 1216; без достижений: 38
Всего достижений: 100802; групп: 28 (в 3 файлах)
Не-UTF-8 строк (сохранены как есть): 1
Legacy-достижений (display строкой): 3
Максимум достижений в одном файле: 5000 — 485450 (Ninja Stealth)
Время: 11.06 с
Ошибок нет.
```

Дополнительно вручную проверено:

- `diff` между оригиналом и собранным файлом Portal 2 (изменены 3 русских поля) показывает ровно эти 3 значения, `added/removed` пусты, число достижений и структура статистики не изменились;
- `build examples/synthetic/project_999001_ru.json -o ...` проходит без указания `--original` (схема находится рядом с проектом), результат перечитывается и проверяется.

## Как тесты работают с реальными файлами

- Реальные схемы Steam используются **только для чтения** и только как источник байтов; все изменения выполняются над временными копиями в `tmp_path` (pytest) или `%TEMP%`.
- `install`/`restore` в тестах и CLI-примерах работают с копиями схем в temp-папках и отдельными `--backup-dir`, а не с `C:\Program Files (x86)\Steam\appcache\stats`.
- **Автотесты не пишут в `appcache\stats` установленного Steam** — это изменение внешней системы (кэша Steam). Механизм установки и восстановления проверен на точных копиях реальных схем (полный цикл backup → install → verify → restore в `test_backup.py` и `test_cli.py`, автооткат при смоделированном сбое). При разработке выполнялся живой тест на установленной игре (extract → перевод → import → install → проверка → restore); отчёт в репозиторий не включён.
- Синтетические схемы (App ID 999001–999004 и др.) генерируются `tests/helpers.py` и не содержат данных реальных игр. Примеры реальных игр в репозиторий не включены.

## Покрытие требований

| Требование | Где проверено |
|---|---|
| Побайтовый round-trip `BIN → internal → BIN` | `test_build_roundtrip.py::test_bin_internal_bin_byte_identical`, `test_real_portal2_roundtrip`, `verify_corpus.py` (1254/1254) |
| Цикл `BIN → CSV → русский → CSV → BIN` с перечитыванием каждого поля | `test_build_roundtrip.py::test_bin_csv_russian_csv_bin_full_flow`, `test_real_portal2_roundtrip`, `test_cli_full_single_game_flow` |
| ё/Ё, кавычки, тире, спецсимволы, пустые описания, длинные строки | `test_schema.py::test_special_characters_and_multiline_translation`, `test_kv.py::test_strings_of_any_length_and_unicode`, демо-набор `demo_achievements()` |
| Несколько языков; русский не ограничен | `test_schema.py::test_apply_translations_replaces_existing_and_junk_values`, `test_build_roundtrip.py::test_adding_a_brand_new_language_to_a_schema_without_it`, `test_formats_project.py` (round-trip с 28 языками в 620 через CLI) |
| Неизвестные поля сохраняются | `test_kv.py::test_order_duplicates_and_unknown_fields_are_preserved`, `test_schema.py::test_apply_translations_adds_russian_and_verifies`, `test_build_roundtrip.py::test_bin_csv_russian_csv_bin_full_flow` (`diff_kv` только по ожидаемым путям) |
| Импорт: переставленные строки, частичные/пустые поля, пустые переводы не затирают, неизвестные ID, дубликаты, сторонние файлы | `test_formats_project.py` (блоки CSV/JSON/YAML) |
| Сопоставление по стабильному ID, а не по порядку/тексту | `test_formats_project.py::test_import_by_internal_id_and_conflicting_ids`, `test_duplicates_and_conflicts`, `test_original_mismatch_is_reported_but_id_wins` |
| Резервная копия, восстановление, защита оригинала | `test_backup.py` (8 тестов), `test_cli.py` (install/backups/restore) |
| Неподдерживаемый вариант (legacy) — сообщить и не трогать файл | `test_schema.py::test_legacy_skipped_and_converted_via_flag`, `test_real_legacy_schema_skips_plain_string_display`, `test_ui_smoke.py::test_gui_legacy_fields_are_read_only` |
| GUI: игры + App ID, список достижений, ID, оригинал, перевод, маркер отсутствия, статус, поиск, фильтр, инлайн-правка, карточка, превью, сохранение проекта, ошибки | `test_ui_smoke.py` (9 тестов) |
| Оформление по DESIGN.md: светлая/тёмная темы, Montserrat, векторные иконки пунктов меню | `test_ui_smoke.py::test_gui_theme_switch_keeps_state`, `test_vector_icons_available` |
| Предупреждение о запущенном Steam и диагностика перезаписи кэша | `test_backup.py::test_install_warns_when_steam_is_running`, `test_backup_record_reports_current_file_state`, `test_process_detection_helpers` |
| Автоустановка в Steam (закрытие Steam, онлайн по умолчанию, `--offline`/`WantsOfflineMode=1`, сторож, повторное применение, уже установленный перевод) | `test_autoinstall.py` (22 теста), `test_cli.py::test_cli_auto_install_command`, `test_ui_smoke.py::test_gui_auto_install_current` |
| Хранитель переводов (восстановление, офлайн-опция, автозапуск, логи) | `test_guard.py` (12 тестов), `test_cli.py::test_cli_guard_commands`, `test_ui_smoke.py` (настройки хранителя) |
| Общий каталог v1 (формат, индекс, клиент, CLI, SHA-256) | `test_catalog.py` (12 тестов), Node-тесты `achlocalizer-integrations/extension/tests/` (сопоставление по `api_name`, подмена DOM, кэш, офлайн) |
| Обложки/hero/логотипы/значки игр и иконки достижений (локальный кэш, кэш artwork, провайдеры с подменённым HTTP) | `test_artwork.py` (8 тестов), `test_ui_smoke.py::test_gui_local_artwork_and_achievement_icons` |
| CLI, batch, машиночитаемый вывод | `test_cli.py` (5 тестов) |
| Steam discovery | `test_steam_discovery.py` (6 тестов) |

## Живой тест на реальной установленной игре (вне автоматического набора)

2026-12-18, App ID **925950 (Here Comes Niko!)** — установленная игра, 7 достижений, в исходной схеме только `english` и `japanese`:

| Этап | Результат |
|---|---|
| Оригинал до теста | 2753 байта, SHA-256 `598374d03d6f9a2bc925eed40e4d7ecd156b249e9132fc7ea2467d3b5a911c92` |
| `extract` → `export` → правка CSV (2 достижения, 4 поля; строки перемешаны) → `import` | `applied: 4`, `skipped_empty: 10`, `unknown: 0`, `conflicts: 0` |
| `install` в реальный `appcache\stats` | `ok: true`, резервная копия `925950-20261218-051504-c2d2db`, `changed: 4`, `added: 4`, verification 4/4 |
| Установленный файл | 3011 байт, SHA-256 `0b8fbc33630f74fc37eca2eebc1c70d1d39f177393bd29b66b532eb545729af2`; `validate` OK; `diff` — ровно 4 добавления языка `russian`; `english`/`japanese` не изменены; `diff_kv` — только 4 пути `stats/1/bits/{0,1}/display/{name,desc}/russian` |
| `backups --app-id 925950` | 1 копия, `status: installed`; копия побайтово равна оригиналу |
| `restore --app-id 925950` | `ok: true`, `sha256: 598374d0…1c92`, `bytes_equal/parses/app_id` OK, статус копии `restored` |
| Файл в Steam после теста | 2753 байта, SHA-256 `598374d0…1c92`, **байты идентичны оригиналу**, `validate` OK, языки снова только `english`, `japanese` |

Материалы и отчёт живого теста во время разработки в репозиторий не включены (тест выполнялся на копии реальной схемы с восстановлением оригинала).

## Что не покрыто автотестами

- Визуальное качество на реальном рабочем столе Windows (offscreen-рендер со встроенной Montserrat проверен по скриншотам; системные шрифты, DPI-масштабирование и нативные диалоги не проверялись).
- Модальные диалоги подтверждения (`QMessageBox`/`QFileDialog`/`QInputDialog`/`QProgressDialog`) — их обработчики вызывают тестируемые методы (`build_to_path`, `import_from`, `export_to`, `save_project_to`, `load_schema`, `load_project_dialog`, `install_current`, `auto_install_current`), но сами окна не кликаются автоматически.
- Автоматическая запись в `appcache\stats` Steam в рамках `pytest` (выполнен отдельный живой тест вручную, см. выше).
- Автоматические тесты не делают сетевых запросов с настоящими ключами (провайдеры проверены с подменёнными HTTP). Вживую вручную проверено: Steam Web API с реальным ключом — 51 иконка Portal 2 (620), скачаны фоновым потоком GUI; SteamGridDB с реальным токеном — hero/logo/icon/cover для 620 (PNG/ICO, 1920×620, 600×900); CDN Steam без ключа — 7/7 иконок Here Comes Niko!; локальный `librarycache` — Portal 2 и Niko.
- Живой прогон `auto-install` на реальном Steam выполнен вручную 2026-12-18 по согласию пользователя (Here Comes Niko! 925950). Первый прогон выявил, что `-offlinemode` без `WantsOfflineMode=1` не переводит Steam в офлайн (клиент стартовал онлайн, сторож применил перевод повторно, но следующий онлайн-запуск снова затёр схему). После добавления правки `loginusers.vdf` (`WantsOfflineMode=1`, `SkipOfflineModeWarning=1`, с бэкапом) второй прогон прошёл без перезаписей: `reapplied: 0`, `final_state: installed`, в логах Steam `Start offline - 1` и `offlineMode=true`; файл схемы 3515 Б, SHA-256 `37c0961c…6e36` (описание: `docs/auto-install.md`). В автотестах управление Steam по-прежнему подменено. Примечание: на момент живого прогона офлайн-настройка включалась всегда; теперь это опция `--offline`, а режим по умолчанию — Steam онлайн + сторож/хранитель.
- Работа под Linux/macOS (код кроссплатформенный, но проверялся на Windows).
