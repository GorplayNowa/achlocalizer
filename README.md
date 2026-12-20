# AchLocalizer

**AchLocalizer** — открытый инструмент для локализации достижений Steam: графический редактор,
командная строка `achloc`, фоновый хранитель переводов, общий подписанный каталог переводов и
интеграции для браузера и клиента Steam.

- Движок и GUI: этот репозиторий, [github.com/GorplayNowa/achlocalizer](https://github.com/GorplayNowa/achlocalizer)
- Каталог переводов: [github.com/GorplayNowa/achlocalizer-catalog](https://github.com/GorplayNowa/achlocalizer-catalog) · [GitHub Pages](https://gorplaynowa.github.io/achlocalizer-catalog/v2/index.json)
- Расширение браузера и плагин Millennium: [github.com/GorplayNowa/achlocalizer-integrations](https://github.com/GorplayNowa/achlocalizer-integrations)
- **Скачать:** [GitHub Releases](https://github.com/GorplayNowa/achlocalizer/releases) — Windows x64 без Python (GUI, CLI, хранитель, документация). Сборки не подписаны сертификатом — проверяйте `SHA256SUMS.txt`.

---

## Содержание

1. [Для обычных пользователей](#1-для-обычных-пользователей)
   - [Описание](#описание)
   - [Плюсы](#плюсы)
   - [Установка и первый запуск](#установка-и-первый-запуск)
   - [Как пользоваться](#как-пользоваться)
   - [Известные проблемы](#известные-проблемы)
   - [ЧаВо](#чаво)
2. [Для разработчиков и локализаторов](#2-для-разработчиков-и-локализаторов)
   - [Архитектура](#архитектура)
   - [Быстрый старт для разработчика](#быстрый-старт-для-разработчика)
   - [CLI `achloc`](#cli-achloc)
   - [Форматы данных](#форматы-данных)
   - [Локализация и Weblate](#локализация-и-weblate)
   - [Публикация в каталог](#публикация-в-каталог)
   - [Безопасность и подпись каталога](#безопасность-и-подпись-каталога)
   - [Расширение и плагин Millennium](#расширение-и-плагин-millennium)
   - [Тестирование, CI и релизы](#тестирование-ci-и-релизы)
3. [Другая информация](#3-другая-информация)
   - [Лицензия](#лицензия)
   - [Авторы и благодарности](#авторы-и-благодарности)
   - [Сторонние компоненты](#сторонние-компоненты)
   - [Дисклеймеры и приватность](#дисклеймеры-и-приватность)
   - [Документация проекта](#документация-проекта)

---

## 1. Для обычных пользователей

### Описание

AchLocalizer помогает перевести названия и описания достижений Steam на русский или любой другой
язык и безопасно применить перевод. Инструмент читает бинарные схемы достижений
`UserGameStatsSchema_<App ID>.bin`, показывает список достижений в удобной таблице и собирает
изменённый файл **без потери остальных данных**: порядок полей, неизвестные ключи, другие языки и
статистика сохраняются побайтово.

Перевод можно устанавливать двумя способами:

- **в локальный кэш Steam** через приложение или хранитель — перевод виден и в клиенте Steam, и в
  оверлее; для этого нужна резервная копия и правильный порядок запуска (см. ниже);
- **без изменения файлов Steam** — через расширение браузера на страницах достижений Steam Community
  или плагин Millennium для библиотеки Steam: они берут готовые переводы из общего каталога.

Дополнительно в комплект входят: командная строка `achloc` для пакетной работы, экспорт/импорт
CSV/JSON/YAML для переводчиков, поддержка Weblate (Gettext PO), общий каталог переводов с подписью
и проверкой целостности, а также фоновый хранитель, который не даёт Steam затереть перевод и не
откатывает новую схему после обновления игры.

**Версия:** 2.0.0 · **Платформа:** Windows (основная), кроссплатформенное ядро и CLI.

### Плюсы

- **Безопасность.** Оригинал никогда не перезаписывается молча: резервная копия → проверка → атомарная
  запись → перечитывание → автоматический откат при ошибке. Любую копию можно восстановить из GUI
  или командой `achloc restore`.
- **Побайтовая точность.** Проверено на всех **1254** схемах достижений реального Steam: пересборка
  без изменений совпадает с оригиналом байт в байт. Неизвестные поля и структура не теряются.
- **Защита от устаревших схем.** Если игра обновилась и схема изменилась, хранитель **не
  восстанавливает старую версию**, а сохраняет новую схему, создаёт отчёт `stale-report.json` и
  безопасный перенос переводов `proposed.bin` по стабильным ID (применить: `achloc guard --apply-transfer <AppID>`).
- **Без ручной правки бинарников.** Редактирование в таблице, поиск, фильтры «непереведённые» и
  «изменённые», карточка достижения, светлая и тёмная темы, обложки/иконки игр и достижений.
- **Готовый перевод для доработки.** Меню **«Каталог» → «Импортировать текущую локализацию…»**
  загружает уже существующий перевод из установленной схемы Steam (`.bin`) или файла каталога
  (`translation.json`), чтобы исправить или дополнить его.
- **Публикация в общий каталог из GUI.** Меню **«Каталог» → «Опубликовать в каталог…»** собирает
  `games/<appid>/<lang>.json` и `index.json` для pull request в каталог.
- **Общий каталог переводов.** Сейчас в подписанном каталоге **17 переводов (368 достижений)**: Here Comes Niko!, Phonopolis, Dark Pals, Gori, At Dead Of Night, What The Dub?!, THE BUTTON, Rental, Dead Watch Demo, Welcome to the Game, Use Your Words и The Jackbox Party Pack 7/8/9. Расширение браузера и плагин Millennium показывают их без изменения файлов Steam; `achloc catalog-install` / `catalog-sync` устанавливают переводы в Steam.
- **Работа без интернета.** Редактор, сборка, установка и восстановление полностью локальны. Интернет
  нужен только для загрузки из каталога/обновления расширений и (необязательно) для иконок.
- **Открытый код и свободная лицензия.** MIT; формат каталога и протоколы открыты, сторонние
  сервисы не обязательны.
- **Несколько способов перевода.** GUI, CSV/JSON/YAML, Weblate PO, пакетные команды `batch-*`,
  установка из каталога (`catalog-install`, `catalog-sync`).

### Установка и первый запуск

#### Windows без Python (рекомендуется)

1. Откройте [GitHub Releases](https://github.com/GorplayNowa/achlocalizer/releases) и выберите версию
   (актуальная — `v2.0.0`).
2. Скачайте нужный архив:
   - `achlocalizer-<версия>-windows-gui-x64.zip` — графический редактор `AchLocalizer.exe`;
   - `achlocalizer-<версия>-windows-cli-x64.zip` — командная строка `achloc.exe`;
   - `achlocalizer-<версия>-windows-guard-x64.zip` — фоновый хранитель `AchLocalizer-Guard.exe`;
   - `achlocalizer-<версия>-docs-and-examples.zip` — документация и синтетические примеры.
3. Распакуйте архив в любую папку и запустите `AchLocalizer.exe`. Python не требуется.
4. Сверьте SHA-256 скачанного архива с `SHA256SUMS.txt` из релиза:
   ```powershell
   Get-FileHash .\achlocalizer-v2.0.0-windows-gui-x64.zip -Algorithm SHA256
   ```

> Сборки Windows **не подписаны** сертификатом code signing, поэтому SmartScreen может показать
> предупреждение «Неизвестный издатель», а антивирус — ложное срабатывание (типично для PyInstaller).
> Скачивайте файлы только из официального релиза и проверяйте SHA-256. Подробнее — [docs/install.md](docs/install.md).

#### Из исходников (Python 3.10+)

```powershell
git clone https://github.com/GorplayNowa/achlocalizer
cd achlocalizer
pip install -e ".[dev]"
achloc --version
python -m pytest
```

Для GUI нужен PySide6, для YAML — PyYAML; для сборки `.exe` — PyInstaller (`scripts\build_exe.ps1`).

#### Хранитель переводов

Чтобы перевод не затирался при запуске Steam онлайн-режиме:

```powershell
achloc guard --install-autostart
```

Или в GUI: «Настройки» → «Хранитель переводов» → автозапуск. По умолчанию Steam остаётся онлайн, а
хранитель восстанавливает перевод после перезаписи. Флажок/флаг `--offline` включает автономный режим
Steam (через `loginusers.vdf` выбранного аккаунта).

### Как пользоваться

1. **Запустите `AchLocalizer.exe`.** Слева появится список установленных игр со схемами достижений
   (или нажмите «Открыть схему…» и выберите `UserGameStatsSchema_*.bin` вручную).
2. **Выберите игру и языки.** Исходный язык обычно `english`, язык перевода — `russian` (можно выбрать
   любой другой или вписать код вручную).
3. **Переводите в таблице.** Двойной клик в колонках «Перевод названия» / «Перевод описания». Пустая
   ячейка означает «не менять»: она не удаляет существующий перевод. Поиск и фильтры помогают найти
   непереведённые или изменённые строки.
4. **Сохраните проект** кнопкой «Сохранить» (`project.json`) — к нему можно вернуться позже.
5. **Соберите файл** кнопкой «Собрать файл…» — получится отдельный `.bin`; оригинал не меняется.
   Для проверки можно использовать `achloc validate <файл>`.
6. **Установите перевод** кнопкой «Установить в Steam…» — с подтверждением, резервной копией,
   проверкой и откатом. Можно выбрать «Установить и перезапустить Steam» (инструмент закроет Steam,
   установит перевод, запустит клиент и проследит за файлом) или «Только установить».
7. **Верните оригинал** при необходимости кнопкой «Восстановить…» — она показывает список резервных
   копий и текущее состояние файла.

Дополнительные действия:

- **«Экспорт…» / «Импорт…»** — CSV, JSON или YAML для переводчиков и обратно. Импорт сопоставляет
  строки по стабильным ID, а не по порядку; пустые ячейки ничего не затирают.
- **«Каталог» → «Импортировать текущую локализацию…»** — взять готовый перевод из установленной
  схемы Steam (`.bin`) или `translation.json` каталога для доработки и изменений.
- **«Каталог» → «Опубликовать в каталог…»** — подготовить файл перевода для PR в общий каталог.
- **«Настройки»** (внизу справа) — ключи Steam Web API / SteamGridDB и загрузка иконок (необязательно).

**Важно про кэш Steam.** `appcache\stats\UserGameStatsSchema_*.bin` — локальный кэш. При запуске
Steam в онлайн-режиме клиент может перезаписать его оригиналом; уже запущенный Steam не видит правку
до перезапуска. Надёжный порядок: **полностью закрыть Steam → установить перевод → запустить Steam в
автономном режиме (или с хранителем) → запустить игру**. Если перевод не нужен в файлах Steam,
используйте расширение браузера или плагин Millennium — они не меняют файлы.

Пошаговые инструкции: [docs/guides/](docs/guides/README.md) — установка, первая локализация, установка
перевода, CLI, Weblate, публикация в каталог, расширение, Millennium, восстановление, диагностика.

### Известные проблемы

- **Сборки Windows не подписаны.** SmartScreen/антивирус может предупреждать о неизвестном издателе
  или блокировать exe. Проверяйте SHA-256 из релиза; добавление папки в исключения — только после
  проверки. Автоматическая проверка антивирусами не проводилась.
- **Steam перезаписывает кэш достижений.** См. «Важно про кэш Steam» выше. Если перевод пропал после
  запуска игры/Steam — проверьте `achloc backups --app-id <id>` (`current_file_state`), установите
  хранитель или используйте автономный режим.
- **Обновление игры меняет схему.** Хранитель не откатывает старую схему: он создаёт
  `%LOCALAPPDATA%\AchLocalizer\installed\<appid>\stale-report.json` и `proposed.bin`. Проверьте отчёт
  и примените перенос `achloc guard --apply-transfer <appid>`; новые достижения останутся на языке
  оригинала, пока вы их не переведёте.
- **Язык клиента Steam.** Русские достижения в Steam отображаются, если язык клиента — русский
  (для него пишется ключ `russian`).
- **Legacy-поля только для чтения.** В 3 достижениях схемы Spacewar (`480`) текст хранится обычной
  строкой, а не языковой картой; GUI их не изменяет. В CLI доступен явный флаг `--convert-legacy`.
- **В GUI нет undo/redo.** Правка ячейки сразу меняет проект; перед закрытием с несохранёнными
  изменениями задаётся вопрос. Очистка ячейки не удаляет существующий перевод из схемы.
- **Расширение и плагин Millennium.** Плагин патчит внутренние JS-файлы Steam и после крупных
  обновлений Steam может перестать применяться (безопасно: текст остаётся исходным, клиент не
  ломается). Внутриигровой оверлей Shift+Tab плагином не проверялся. После установки/обновления
  `.star` полностью перезапустите Steam: кнопка Reload в Millennium 3.7.0 может вернуть ошибку
  `Function not found: Core_ReloadPlugin`.
- **Реальный Firefox и Chrome (кроме Edge Chromium) вживую не проверялись.** Манифесты собираются и
  проверяются синтаксически; Chromium-путь протестирован в Edge.
- **Weblate.** Production-инстанс Weblate не настраивался; API-клиент проверен моками. Для реального
  использования настройте компонент по [docs/weblate.md](docs/weblate.md) и передавайте токен только
  через переменные окружения.
- **Linux/macOS.** В CI проверяется кроссплатформенное ядро и CLI; GUI и Windows-механизмы
  (реестр, автозапуск, `loginusers.vdf`) — только Windows.
- **Каталог.** Подпись официального каталога защищает от подмены, но не заменяет ревью переводов.
  Пользовательские зеркала без подписи допустимы только вне официального URL.

Полный список краевых случаев — [docs/limitations.md](docs/limitations.md).

### ЧаВо

**Где скачать программу?**
В [GitHub Releases](https://github.com/GorplayNowa/achlocalizer/releases): отдельные архивы GUI, CLI,
хранителя и документации. Для запуска не нужен Python.

**Это безопасно? Изменяет ли программа файлы игры?**
AchLocalizer не трогает файлы игры и счётчики достижений. При установке изменяется только локальная
схема в кэше Steam (`appcache\stats`) — с резервной копией, проверкой и автооткатом. Можно вообще не
менять файлы Steam: собирать `.bin` для проверки или показывать переводы через расширение/плагин.

**Почему перевод не виден в Steam?**
Проверьте по порядку: 1) совпадает ли App ID; 2) язык клиента Steam — русский; 3) Steam был закрыт при
установке; 4) Steam не перезаписал файл при онлайн-запуске (запустите с хранителем или в автономном
режиме). Диагностика: `achloc backups --app-id <id>` → `current_file_state`.

**Steam обновил игру — перевод пропал, что делать?**
Запустите хранитель или `achloc guard --once`; при изменении схемы появится `stale-report.json` и
`proposed.bin` в `%LOCALAPPDATA%\AchLocalizer\installed\<appid>\`. Примените перенос:
`achloc guard --apply-transfer <appid>` или пересоберите проект из новой схемы. Хранитель специально
не откатывает новую схему, чтобы не потерять новые достижения.

**Можно ли перевести на другой язык, а не на русский?**
Да. В GUI выберите «Язык перевода» (de, fr, uk, zh-CN и т. д.) или впишите свой код. В каталоге
`language` — код языка Steam (`russian`, `german`, …), совпадающий с именем файла.

**Как доработать уже существующий перевод?**
Откройте схему и выберите **«Каталог» → «Импортировать текущую локализацию…»** — источником может быть
установленная схема Steam (`.bin`) или `translation.json` из каталога. Либо импортируйте CSV/YAML/JSON
кнопкой «Импорт…».

**Как отправить перевод в общий каталог?**
В GUI: сохраните проект → **«Каталог» → «Опубликовать в каталог…»** → укажите папку `catalog/v2`
клона репозитория `achlocalizer-catalog`, версию, лицензию и авторов. Затем проверьте
`python tools/validate_catalog.py catalog/v2`, закоммитьте файл и `index.json` и откройте PR в ветку
`community`. После ревью перевод попадает в `release`, где CI подписывает и публикует каталог.
Подробно — [docs/guides/06-publish-catalog.md](docs/guides/06-publish-catalog.md).

**Можно ли удалить перевод, очистив ячейку?**
Нет: пустая ячейка означает «не менять», старый текст в схеме останется. Чтобы вернуть оригинал,
используйте «Восстановить…» или `achloc restore`.

**Где хранятся резервные копии и установленные переводы?**
В `%LOCALAPPDATA%\AchLocalizer\`: `backups\<app_id>\<backup_id>\`, `installed\<appid>\` (данные
хранителя), `catalog\` (кэш каталога), `artwork\` (кэш иконок). Проекты сохраняются туда, куда вы
их сохранили.

**Нужен ли интернет и ключи API?**
Редактор, сборка, установка, CLI и хранитель работают полностью офлайн. Ключи Steam Web API и
SteamGridDB необязательны и нужны только для загрузки иконок/обложек; ключи хранятся локально в
QSettings в открытом виде. Загрузку иконок с CDN Steam без ключа можно отключить в «Настройках».

**Почему SmartScreen предупреждает?**
Сборки пока не подписаны сертификатом. Сверяйте SHA-256 с `SHA256SUMS.txt`; это единственный
официальный источник сборок.

**Работает ли на Linux/macOS?**
CLI и кроссплатформенное ядро работают (в CI есть Linux-прогон core-тестов). GUI ориентирован на
Windows; на других ОС возможны отличия шрифтов и поведения системных механизмов. Путь к Steam можно
указать через `--steam` или `STEAM_PATH`.

**Расширение не переводит страницу достижений / в popup «Кэш каталога пока пуст».**
После установки или обновления расширения перезагрузите его в `chrome://extensions` / `vivaldi://extensions` («Обновить») и обязательно обновите саму страницу (F5): content script не внедряется в уже открытые вкладки. Поддерживаются и страницы профиля `/id/<name>/achievements/<appid>`, `/profiles/<id>/achievements/<appid>` (с версии 0.1.1). Для диагностики откройте страницу с `?achloc_debug=1` и проверьте консоль.

**Плагин Millennium показывает «столкнулся с ошибками» — что делать?**
Полностью закройте и снова запустите Steam. Установка/обновление `.star` при запущенном клиенте и
кнопка Reload в Millennium 3.7.0 могут оставлять ошибку в карточке плагина. После перезапуска плагин
запускается в статусе `running` и загружает каталог.

**Сколько достижений поддерживается? Есть ли ограничения на длину?**
Искусственных ограничений в 127/128 байт нет; поддерживаются строки любой длины, WIDESTRING, UINT64,
COLOR и др. Проверено на 1254 схемах (100 802 достижения). Названия статистик (не достижений) не
локализуются. См. [docs/limitations.md](docs/limitations.md).

---

## 2. Для разработчиков и локализаторов

### Архитектура

Три независимых репозитория без циклических зависимостей:

```
achlocalizer (движок, GUI, CLI, хранитель)
  core/       lossless KeyValues, schema, backup, ed25519, languages
  formats/    csv/json/yaml, pofmt.py, weblate_api.py
  steam/      discovery, control (VDF), autoinstall, guard
  catalog.py  клиент/сборка каталога v1, подпись, модерация
        │ HTTP, Ed25519 + SHA-256
        ▼
achlocalizer-catalog (данные + подпись + GitHub Pages)
  catalog/v2/index.json(.sig/.pub), games/<appid>/<lang>.json
  tools/validate_catalog.py, tools/build_index.py, tools/sign_index.py
        │
        ▼
achlocalizer-integrations (потребители каталога)
  extension/   Chrome/Edge/Firefox MV3
  millennium/  Lua backend + TS/React frontend (Starlight)
```

- Движок не импортирует интеграции; интеграции не импортируют движок; каталог — только статические
  JSON-данные и stdlib-инструменты.
- Формат каталога v1 (`achlocalizer-catalog` / `achlocalizer-translation`) и публичный ключ
  Ed25519 `aa2121d0…ad970` зафиксированы; приватный ключ хранится только в GitHub Environment
  `release-signing` и локальном `.secrets/` (не коммитится).
- Ветки каталога: `release` (защищена PR + CODEOWNERS + review + `validate`, запрет force-push и
  удаления) и `community` (PR сообщества, только `validate`, без деплоя). Pages деплоится только из
  `release`.

Подробное описание формата и решений — [docs/architecture.md](docs/architecture.md),
[docs/format.md](docs/format.md), [docs/AUDIT.md](docs/AUDIT.md), [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md).

### Быстрый старт для разработчика

```powershell
git clone https://github.com/GorplayNowa/achlocalizer
cd achlocalizer
pip install -e ".[dev]"
python -m pytest                         # 167 passed, 1 skipped (168 тестов)
achloc --version
python -m achlocalizer --smoke-test examples\synthetic\UserGameStatsSchema_999001.bin
```

- Python 3.10+ (проверено 3.10 и 3.12), PySide6, PyYAML; тесты — pytest.
- Полный корпус реальных схем (только чтение):

  ```powershell
  $env:ACHLOC_TEST_FULL_CORPUS = "1"
  python -m pytest tests/test_real_corpus.py -s
  # или
  python scripts/verify_corpus.py
  ```

- Сборка Windows exe: `powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1` →
  `dist\AchLocalizer\AchLocalizer.exe`, `dist\achloc\achloc.exe`, `dist\AchLocalizer-Guard\AchLocalizer-Guard.exe`.
- Публикация релиза: тег `v*` → `.github/workflows/release.yml` (тесты → PyInstaller → smoke без
  Python → архивы + `SHA256SUMS.txt` → GitHub Release). CI: `.github/workflows/ci.yml` (Windows
  3.10/3.12, Linux core, GUI smoke).

Правила вклада: [CONTRIBUTING.md](CONTRIBUTING.md); уязвимости — [SECURITY.md](SECURITY.md).

### CLI `achloc`

Каждая команда поддерживает `--json`; код 0 — успех, 1 — ошибка. Основные группы:

| Задача | Команды |
|---|---|
| Найти/проверить | `discover`, `info`, `validate`, `languages`, `diff` |
| Проект и обмен | `extract`, `export`, `import`, `build` |
| Установка | `apply`, `install`, `auto-install` |
| Хранитель и бэкапы | `guard` (`--once`, `--apply-transfer`, `--restore-loginusers`, `--install-autostart`), `backups`, `restore` |
| Каталог | `catalog-bundle`, `catalog-index`, `catalog-install`, `catalog-sync` |
| Weblate | `weblate-export`, `weblate-import`, `weblate-pull`, `weblate-push` |
| Пакетно | `batch-extract`, `batch-build` |

Пример полного цикла:

```powershell
achloc extract 925950 -o project.json
achloc export project.json -o items.csv          # переводчику
achloc import project.json items.csv
achloc build project.json -o localized.bin
achloc auto-install project.json                 # закрыть Steam → установить → запустить + хранитель
achloc backups --app-id 925950
achloc restore --app-id 925950
```

Справка по параметрам, JSON-ответам и переменным окружения — [docs/cli.md](docs/cli.md).

### Форматы данных

- **Бинарная схема:** Valve KeyValues (`BEGIN`, `STRING`, `INT32`, `FLOAT32`, `POINTER`,
  `WIDESTRING`, `COLOR`, `UINT64`, `END`), строки любой длины, сохраняются порядок, дубликаты,
  неизвестные поля и завершающий маркер. Кодировки: UTF-8, fallback cp1252/Latin-1; новые строки
  пишутся в UTF-8.
- **Проект редактора** (`project.json`, формат `achlocievement-localization` v1): стабильные ID,
  оригинал, перевод, `existing_in_schema`, `changed`. Для сборки нужен исходный `.bin`.
- **Обмен:** CSV flat/wide (UTF-8/BOM, cp1251, cp1252; `, ; tab |`), JSON, YAML; импорт SAL-CSV
  (`<API>_opis` и т. п.). Пустой перевод = «не менять»; сопоставление по ID, а не по порядку.
- **Каталог v1** (`translation.json`, формат `achlocalizer-translation` v1):

  ```json
  {
    "format": "achlocalizer-translation",
    "format_version": 1,
    "app_id": "925950",
    "game": "Here Comes Niko!",
    "language": "russian",
    "source_language": "english",
    "version": "1.0.0",
    "updated_at": "2026-12-18T12:00:00Z",
    "authors": ["..."],
    "license": "CC-BY-4.0",
    "schema_sha256": ["..."],
    "entries": {
      "FROG_FAN": {"title": "Фанат лягушек.", "description": "Коснуться лягушек 1000 раз."}
    }
  }
  ```

- **Gettext PO (Weblate):** `msgctxt` = `achievement/<KEY>/title|description`,
  `group/<GROUP_ID>/title`; `msgid` — исходный английский текст, `msgstr` — перевод. Язык —
  по карте `formats/pofmt.py` (`ru→russian`, `de→german`, `pt_BR→brazilian`, …).

Подробности: [docs/format.md](docs/format.md), [docs/catalog.md](docs/catalog.md).

### Локализация и Weblate

```powershell
achloc extract 925950 -o project_925950_ru.json
achloc weblate-export project_925950_ru.json -o po/ru.po
# переводчики работают в Weblate/Git; файл можно получить через git pull или API:
achloc weblate-pull myproject achievement-925950 --lang ru -o po/ru.po
achloc weblate-import project_925950_ru.json po/ru.po
achloc build project_925950_ru.json -o UserGameStatsSchema_925950_ru.bin
```

Правила импорта PO: перестановка строк не важна; пустой `msgstr` не стирает перевод; отсутствующие
строки не удаляются; неизвестные ID и расхождения `msgid` попадают в отчёт; несовпадение App ID или
языка — ошибка (язык можно осознанно переопределить `--force-language`). API-токен берётся только из
`WEBLATE_TOKEN` (URL — `WEBLATE_URL`), не из аргументов и не из файлов. Настройка компонента Weblate
и пример конфигурации — [docs/weblate.md](docs/weblate.md) и `docs/weblate-component.example.json`.

Для доработки существующего перевода в GUI используйте **«Каталог» → «Импортировать текущую
локализацию…»** (схема `.bin` или `translation.json`) либо `import` для CSV/JSON/YAML.

### Публикация в каталог

**GUI:** «Каталог» → «Опубликовать в каталог…» → папка `catalog/v2` репозитория каталога, игра,
версия, лицензия, авторы, описание, пересборка `index.json`.

**CLI:**

```powershell
git clone https://github.com/GorplayNowa/achlocalizer-catalog
cd achlocalizer-catalog
git checkout community
git checkout -b add-925950-russian
achloc catalog-bundle ../project_925950_ru.json --out catalog/v2 `
    --version 1.0.0 --license CC-BY-4.0 --author "Ваше имя" `
    --updated-at 2026-12-18T12:00:00Z --game "Here Comes Niko!"
python tools/validate_catalog.py catalog/v2
python tools/build_index.py catalog/v2
git add catalog/v2 && git commit -m "Add Here Comes Niko! (russian)"
git push -u origin add-925950-russian
```

Откройте PR в `community`. После проверки `validate` и ревью мейнтейнер переносит перевод в `release`;
из `release` CI подписывает `index.json` Ed25519-ключом и публикует GitHub Pages. В каталог попадают
только непустые переводы по стабильным ID — без исходных схем, `.bin` и английских текстов. Старые
переводы в `release` не перезаписываются без объяснения и одобрения. Правила — в
`achlocalizer-catalog/CONTRIBUTING.md`, `SECURITY.md`, `MAINTAINERS.md`.

### Безопасность и подпись каталога

- **Ed25519 (RFC 8032):** `core/ed25519.py` (движок), `tools/ed25519.py` + `tools/sign_index.py`
  (каталог), tweetnacl в расширении и плагине. Клиенты проверяют подпись `index.json.sig` по
  публичному ключу `CATALOG_PUBLIC_KEY_HEX` и SHA-256 каждого файла перевода; при недоступности сети
  используется кэш.
- **Ключи:** приватный seed — только в GitHub Environment secret `CATALOG_SIGNING_KEY` (environment
  `release-signing` допускает только ветку `release`) и локальном `.secrets/`; в репозитории и логи
  не попадает. API-токены (Weblate, Steam Web API, SteamGridDB) — только в переменных окружения или
  локальных QSettings; не коммитить.
- **Модерация текста:** запрещены HTML/скрипты, `javascript:`/`data:text/html`, управляющие и
  невидимые/bidi-символы, NUL; лимиты title ≤ 1024, description ≤ 8192.
- **Безопасная запись:** `atomic_write` (tmp + fsync + replace), проверка неизменности файла между
  бэкапом и записью, перечитывание и разбор, автооткат; `loginusers.vdf` правится только у
  однозначно выбранного аккаунта, остальные байты сохраняются.
- **Уязвимости:** приватный security advisory; см. [SECURITY.md](SECURITY.md) и `achlocalizer-catalog/SECURITY.md`.

### Расширение и плагин Millennium

Репозиторий [achlocalizer-integrations](https://github.com/GorplayNowa/achlocalizer-integrations):

- **Расширение (Chrome/Edge/Vivaldi, Firefox 128+, версия 0.1.1):** страницы `steamcommunity.com/achievements/<appid>`,
  `/id/<name>/achievements/<appid>`, `/profiles/<id>/achievements/<appid>`, `/stats/*` и старые страницы статистики. Привязка DOM-строки достижения к `api_name` по имени, описанию и иконкам
  (неоднозначные строки пропускаются — глобальной замены по тексту нет). Проверка подписи каталога и
  SHA-256, кэш, настройки языка/URL. Тесты: `node extension/tests/core.test.cjs`,
  `content.test.cjs`; сборка: `python extension/tools/build_targets.py`.
- **Плагин Millennium 3.4+ (проверено на 3.7.0, Starlight):** Lua backend (`config`, HTTP RPC) +
  TS/React frontend; патчит оба парсера `GetGameAchievements` в `chunk~*.js`, подменяет названия и
  описания по `api_name`; fail-safe при изменении Steam UI. Сборка: `npm ci && npm run prepare &&
  npm run typecheck && npm run build` в `millennium/`; тесты: `catalog.test.mjs`,
  `check_backend.py` (lupa + реальный chunk). **После установки `.star` полностью перезапустите
  Steam** (см. «Известные проблемы»).
- Установка: архивы Chrome/Edge, Firefox и Millennium из
  [релизов интеграций](https://github.com/GorplayNowa/achlocalizer-integrations/releases/tag/v0.1.1).
  Подробно — `extension/README.md`, `millennium/README.md`.

### Тестирование, CI и релизы

- **Движок:** 168 тестов (`167 passed, 1 skipped`); skip — полный корпус 1254 схем, требующий
  установленного Steam (`ACHLOC_TEST_FULL_CORPUS=1`). Покрыты KeyValues, схемы, форматы, сборка,
  бэкапы/откат, `loginusers.vdf`, guard (stale/transfer), каталог/подпись/модерация, Weblate,
  CLI/GUI, включая публикацию в каталог и импорт текущей локализации. Матрица — [docs/testing.md](docs/testing.md).
- **CI:** движок — Windows 3.10/3.12 (импорт всех модулей, CLI smoke, pytest, offscreen Qt), Linux
  core, GUI smoke; каталог — `Catalog` (release: validate → sign → Pages; community: validate);
  интеграции — JS/Lua/сборка Chrome+Firefox+Millennium, контрактный тест с каталогом.
- **Релизы:** по тегу `v*` (`release.yml`): тесты → PyInstaller → smoke frozen exe → ZIP-архивы +
  `SHA256SUMS.txt` → GitHub Release. Версия сейчас — `1.1.0` (`achlocalizer`), `0.1.1`
  (`achlocalizer-integrations`). Проверка перед публикацией обязательна; секреты и приватные ключи
  не коммитятся; крупные изменения — в отдельных ветках/PR.
- **Аудит:** [docs/AUDIT.md](docs/AUDIT.md) (найденные проблемы и исправления),
  [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md) (итоги, ограничения), [docs/release-notes.md](docs/release-notes.md).

---

## 3. Другая информация

### Лицензия

- Код движка, GUI, CLI, инструментов и документации — **MIT License**; полный текст — [LICENSE](LICENSE).
- Скрипты каталога (`achlocalizer-catalog/tools/`) — MIT.
- Переводы в каталоге распространяются под лицензией, указанной в поле `license` каждого файла
  (по умолчанию `CC-BY-4.0`). Отправляя PR, автор подтверждает право публикации на этих условиях.
- Вклад в репозиторий принимается на условиях MIT (см. [CONTRIBUTING.md](CONTRIBUTING.md)).

### Авторы и благодарности

- **AchLocalizer contributors** — разработка, документация, переводы и тестирование.
- **Основной мейнтейнер и ответственный за релизную ветку каталога:** [@GorplayNowa](https://github.com/GorplayNowa)
  (см. `achlocalizer-catalog/MAINTAINERS.md`).
- Сообществу переводчиков и тестировщиков — за переводы, сообщения об ошибках и проверку на реальных
  схемах Steam.
- Отдельная благодарность проектам, чьи открытые форматы и документация помогли сверять поведение
  (реализация AchLocalizer написана с нуля; см. [docs/research.md](docs/research.md)).

### Сторонние компоненты

Полный перечень — [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md):

- **PySide6 / Qt for Python** — LGPLv3 (используется по LGPLv3).
- **PyYAML** — MIT.
- **PyInstaller** (только сборка exe) — GPLv2 с исключением для собранных приложений.
- **Montserrat** (шрифты в `src/achlocalizer/assets/fonts/`) — SIL Open Font License 1.1.
- **tweetnacl** (расширение/плагин) — Public Domain / Unlicense (см.
  `achlocalizer-integrations/extension/vendor/tweetnacl.LICENSE`).
- **Starlight / Millennium SDK** (сборка плагина) — лицензии соответствующих проектов.

### Дисклеймеры и приватность

- **Не связано с Valve.** AchLocalizer — независимый открытый проект; он не одобрен Valve Corporation
  и не связан с ней. Steam, Valve и названия игр/достижений являются товарными знаками их
  правообладателей и используются только для описания совместимости. В каталоге хранятся только
  пользовательские переводы строк, без оригинальных текстов и файлов игр.
- **Гарантии отсутствуют.** Программа предоставляется «как есть» (MIT), без явных или подразумеваемых
  гарантий. Установка перевода изменяет локальный кэш Steam на вашем компьютере; решение об установке,
  автономном режиме и правке `loginusers.vdf` принимает пользователь. Перед изменениями всегда
  создаётся резервная копия, но ответственность за использование лежит на пользователе.
- **Внешние сервисы.** Steam, GitHub, Steam Web API, SteamGridDB, CDN Steam и Weblate — сторонние
  сервисы с собственными правилами и доступностью; их изменения могут влиять на работу интеграций и
  загрузку материалов. Плагин Millennium патчит внутренние JS-файлы Steam и может потребовать
  обновления после крупных обновлений клиента (при несовпадении шаблона безопасно не применяется).
- **Приватность.** Телеметрии нет. Локальные данные (проекты, бэкапы, кэш каталога/иконок, настройки
  QSettings) остаются на компьютере. Сетевые запросы выполняются только для: загрузки каталога с
  GitHub Pages (движок/расширение/плагин), необязательной загрузки иконок с CDN Steam или Steam Web
  API / SteamGridDB при включённой опции/ключе, и обращений к Weblate при явном вызове
  `weblate-pull/push`. Ключи API хранятся в QSettings в открытом виде и не передаются третьим
  сторонам, кроме соответствующего сервиса.
- **Каталог.** Переводы добавляются сообществом; модерация и ревью снижают риски, но не гарантируют
  отсутствие ошибок в тексте. Подпись Ed25519 подтверждает целостность и авторство релизного индекса,
  а не качество каждого перевода.
- **Медицинские/юридические и прочие советы.** Документация носит технический характер и не является
  юридической консультацией по лицензиям игр; перед публикацией переводов убедитесь, что у вас есть
  на это право.

### Документация проекта

| Документ | Для кого | Содержание |
|---|---|---|
| [docs/guides/](docs/guides/README.md) | пользователи | 10 пошаговых инструкций: установка, первая локализация, установка перевода, CLI, Weblate, публикация в каталог, расширение, Millennium, восстановление, диагностика |
| [docs/install.md](docs/install.md) | пользователи | установка Windows-сборок и из исходников |
| [docs/limitations.md](docs/limitations.md) | все | честный список ограничений и краевых случаев |
| [docs/steam-cache.md](docs/steam-cache.md) | пользователи | почему Steam затирает перевод и как это обойти |
| [docs/guard.md](docs/guard.md) | пользователи/разработчики | хранитель, stale-schema, перенос переводов |
| [docs/catalog.md](docs/catalog.md) | локализаторы/разработчики | формат каталога v1, публикация, подпись, GUI/CLI |
| [docs/weblate.md](docs/weblate.md) | локализаторы | Gettext PO, компонент Weblate, API, ограничения |
| [docs/cli.md](docs/cli.md) | разработчики/скрипты | все команды `achloc`, JSON-ответы, env |
| [docs/architecture.md](docs/architecture.md), [docs/format.md](docs/format.md) | разработчики | устройство, бинарный формат, форматы обмена |
| [docs/testing.md](docs/testing.md) | разработчики | состав тестов, корпус, результаты |
| [docs/AUDIT.md](docs/AUDIT.md), [docs/FINAL_REPORT.md](docs/FINAL_REPORT.md), [docs/release-notes.md](docs/release-notes.md) | разработчики/мейнтейнеры | аудит, итоговый отчёт, история версий |
| [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | контрибьюторы | правила вклада, безопасность, лицензии |
| [achlocalizer-catalog](https://github.com/GorplayNowa/achlocalizer-catalog#readme), [achlocalizer-integrations](https://github.com/GorplayNowa/achlocalizer-integrations#readme) | локализаторы/разработчики | каталог, расширение, плагин Millennium |
