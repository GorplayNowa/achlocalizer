# Общий каталог переводов (catalog v2)

Каталог — статический набор JSON-файлов, который публикуется из отдельного репозитория
(`achlocalizer-catalog`) через GitHub Pages. Он не требует сервера и используется:

- **расширением браузера** (`achlocalizer-integrations/extension`) — подмена названий и описаний
  достижений на страницах Steam Community;
- **плагином Millennium** (следующий этап) — подмена текста в интерфейсе клиента Steam;
- **файловым модулем** `achloc catalog-install` — сборка схемы из локального оригинала Steam
  и установка через автоустановку/хранитель (в том числе в тихом режиме для установщика
  локализации).

Редактор нужен только авторам переводов; пользователям — нет.

## Формат

`catalog/v2/index.json` (генерируется, вручную не редактируется):

```json
{
  "format": "achlocalizer-catalog",
  "format_version": 1,
  "generated_at": "2026-12-18T12:00:00Z",
  "base_url": "",
  "entries": [
    {
      "app_id": "925950",
      "game": "Here Comes Niko!",
      "language": "russian",
      "version": "1.0.0",
      "updated_at": "2026-12-18T12:00:00Z",
      "path": "games/925950/russian.json",
      "sha256": "925d14d91d8ca2bb915b05e6cba6327d6216be61a75dffeb9a3c3b3f2c68f3a4",
      "size": 1646,
      "achievements": 7,
      "fields": 14,
      "schema_sha256": ["598374d03d6f9a2bc925eed40e4d7ecd156b249e9132fc7ea2467d3b5a911c92"],
      "authors": ["AchLocalizer contributors"],
      "license": "CC-BY-4.0"
    }
  ]
}
```

`catalog/v2/teams/<profile_id>/games/<appid>.json` (исходный перевод):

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
  "authors": ["AchLocalizer contributors"],
  "license": "CC-BY-4.0",
  "schema_sha256": ["598374d03d6f9a2bc925eed40e4d7ecd156b249e9132fc7ea2467d3b5a911c92"],
  "entries": {
    "FROG_FAN": {
      "title": "Фанат лягушек.",
      "description": "Коснуться лягушек 1000 раз."
    }
  }
}
```

Правила:

- В каталоге только **переведённые строки** по стабильным ID (ключ достижения/группы из проекта).
  Оригинальный английский текст, исходные схемы и собранные `.bin` не хранятся и не публикуются.
- Пустой перевод = «не менять»: пустые поля и достижения в файл не попадают.
- `language` — код языка Steam, совпадает с именем файла (`russian.json` → `russian`).
- `schema_sha256` — отпечатки схем, для которых перевод актуален. Если у пользователя схема
  новее, `catalog-install` применяет перевод по стабильным ID и предупреждает, что новые строки
  остались на исходном языке.
- Файлы валидируются по `format`, `format_version`, `app_id`, `language`, `entries`, SHA-256 и
  отсутствию NUL; искусственных ограничений длины строк нет.

## Публикация и импорт в GUI

- **«Каталог» → «Опубликовать в каталог…»**: диалог с папкой `catalog/v1`, названием игры, версией,
  лицензией, авторами и описанием. Создаёт `teams/<profile_id>/games/<appid>.json` (только переведённые поля,
  без исходной схемы и английских текстов) и по флажку пересобирает `index.json`; показывает SHA-256
  и следующие шаги (validate, PR в `community`).
- **«Каталог» → «Импортировать текущую локализацию…»**: загружает готовый перевод в текущий проект
  для доработки — из установленной схемы Steam (`.bin`, целевой язык проекта) или из файла каталога
  `translation.json` (проверяются App ID и язык; пустые строки не затирают существующие, неизвестные
  ID/поля перечисляются в отчёте). После правок перевод можно снова собрать, установить и опубликовать.

## Команды CLI

### `catalog-bundle` — собрать файл для каталога из проекта

```powershell
achloc catalog-bundle project.json --out catalog/v1 `
    --version 1.0.0 --license CC-BY-4.0 --author "Ваше имя" `
    --updated-at 2026-12-18T12:00:00Z --game "Название игры" --json
```

Создаёт `catalog/v2/teams/<profile_id>/games/<appid>.json`. В `entries` попадают только непустые
переводы проекта; исходные английские строки не копируются.

### `catalog-index` — проверить переводы и собрать `index.json`

```powershell
achloc catalog-index catalog/v1 --json
```

Сканирует `games/*/*.json`, проверяет каждый файл, считает SHA-256/размер и записывает
`index.json` (по умолчанию рядом с `games/`). `generated_at` по умолчанию равен самому свежему
`updated_at` из переводов — индекс не меняется от каждого запуска.

### `catalog-sync` — установить/обновить все доступные переводы разом

```powershell
achloc catalog-sync --lang russian --dry-run --json          # что будет установлено
achloc catalog-sync --lang russian --guard-autostart         # установить всё + автозапуск хранителя
achloc catalog-sync --translation-file ... # (для одного файла используйте catalog-install)
```

Компаньон для пользователя/установщика: находит локальные схемы для всех записей каталога
выбранного языка, собирает и устанавливает переводы (бэкап + проверка), регистрирует их в хранителе,
один раз перезапускает Steam (опционально в офлайн-режиме) и может добавить хранитель в автозапуск.

### `catalog-install` — установить перевод пользователю

```powershell
# из локального файла (без сети; для установщика локализации):
achloc catalog-install --translation-file russian.json --original "C:\...\UserGameStatsSchema_925950.bin" --quiet

# из каталога GitHub Pages (по App ID; язык по умолчанию russian):
achloc catalog-install 925950 --lang russian --offline --no-relaunch

# только собрать .bin, ничего не устанавливать:
achloc catalog-install 925950 --original schema.bin -o out.bin

# из собственного зеркала каталога:
achloc catalog-install 925950 --catalog-url https://example.test/catalog/v1/index.json --cache-dir C:\cache
```

Что делает команда:

1. Берёт перевод из `--translation-file` или из каталога (`index.json` → запись App ID + языка →
   файл перевода). Загруженное кэшируется в `--cache-dir` (по умолчанию
   `%LOCALAPPDATA%\AchLocalizer\catalog`), проверяется по SHA-256 из индекса;
   при недоступности сети используется кэш. Адрес каталога по умолчанию —
   `https://gorplaynowa.github.io/achlocalizer-catalog/v2/index.json` (переменная окружения
   `ACHLOC_CATALOG_URL` или `--catalog-url`).
2. Находит исходную схему: `--original` (файл или App ID), иначе `UserGameStatsSchema_<appid>.bin`
   в Steam (`--steam` или автоопределение).
3. Собирает схему из **локального** оригинала через lossless-движок `apply_translations`
   (проверка App ID, перечитывание, неизменность остальных полей).
4. Запускает автоустановку: по умолчанию Steam закрывается, перевод устанавливается с резервной
   копией, Steam запускается и 30 с охраняется сторожем; `--offline` дополнительно включает
   автономный режим (`WantsOfflineMode=1` в `loginusers.vdf` + `-offlinemode`). `--no-relaunch`
   не запускает Steam.
5. Регистрирует перевод в хранителе (`installed/<appid>/`) и по желанию `--guard-autostart`
   добавляет хранитель в автозапуск Windows.

`--quiet` — тихий режим для установщика: при успехе ничего не печатает, при ошибке пишет ошибки в
stderr и возвращает код 1. `--json` печатает полный отчёт (сборка, автоустановка, регистрация).

## Безопасность и подпись релизного каталога

- Ветки репозитория: `community` — открытые PR сообщества (только проверка `validate`, без деплоя);
  `release` — защищённая ветка одобренных переводов (PR + CODEOWNERS, запрет force-push/удаления,
  только из неё деплоится GitHub Pages). Прямые правки утверждённых переводов в `release` невозможны
  без ревью; авторство и изменения проверяются в PR.
- Релизный `catalog/v2/index.json` подписывается Ed25519-ключом в защищённом CI-environment
  `release-signing`; публикуются `index.json.sig` и `index.pub`. Приватный ключ хранится только в
  GitHub Environment secret и локальном `.secrets`, в репозиторий не попадает.
- Клиенты (`CatalogClient` с официальным URL, расширение браузера, плагин Millennium) требуют
  валидную подпись для официального каталога на `gorplaynowa.github.io` и проверяют SHA-256 каждого
  файла перевода по подписанному индексу. Для локальных/пользовательских зеркал подпись
  проверяется, если файл `.sig` присутствует.
- Валидатор отклоняет управляющие символы, bidi/невидимые символы (спуфинг), HTML-разметку,
  `javascript:`/`data:text/html`, ограничивает длину title/description (1024/8192 символов).
  Ссылки в переводе допустимы, но требуют ручной проверки ревьюером; реклама/фишинг запрещены.
  Подробнее — `SECURITY.md`, `CONTRIBUTING.md` в репозитории каталога.

## Репозиторий каталога

Структура репозитория `achlocalizer-catalog`:

```
catalog/v1/index.json
catalog/v1/games/<appid>/<language>.json
catalog/v1/.nojekyll
tools/validate_catalog.py     # только stdlib
tools/build_index.py          # только stdlib, тот же формат, что в движке
.github/workflows/catalog.yml # валидация PR, сборка индекса, деплой GitHub Pages
```

GitHub Actions на каждый PR валидирует переводы и проверяет, что `index.json` актуален; после
merge пересобирает индекс и публикует `catalog/` на GitHub Pages. Публичный URL для организации
`achlocalizer` — `https://gorplaynowa.github.io/achlocalizer-catalog/v2/index.json`.

## Расширение браузера

`achlocalizer-integrations/extension` (Manifest V3, Chrome/Edge/Firefox):

- работает на `steamcommunity.com/achievements/<appid>`, `steamcommunity.com/id/<name>/achievements/<appid>`,
  `steamcommunity.com/profiles/<id>/achievements/<appid>`, `/stats/*` и старых страницах статистики
  (поддержка страниц профиля — с версии расширения 0.1.1);
- читает `api_name`, название и описание достижений из SSR-данных (`#valve-ssr-data` на старых
  страницах или `window.SSR` через `page-bridge.js` в MAIN world на новых); каталог не должен
  хранить английские строки — сопоставление идёт по `api_name`;
- загружает `index.json` и перевод через фоновый service worker (с проверкой SHA-256), кэширует
  в `storage.local`, при недоступности сети использует кэш;
- заменяет текстовые узлы, сохраняя пробелы, и следит за перерисовкой React через `MutationObserver`;
- настройки: включение, язык, адрес каталога, частота обновления, очистка кэша;
- ничего не меняет в файлах Steam и не требует офлайн-режима.

## Ограничения

- Каталог не заменяет установку схемы для внутриигрового оверлея Shift+Tab: расширение браузера
  влияет только на веб-страницы Steam Community, плагин Millennium — на интерфейс клиента (если
  Steam UI позволяет перехватить данные). Для оверлея и игр, читающих схему из `appcache\stats`,
  нужен файловый модуль + хранитель.
- При обновлении игры схема может измениться; перевод применяется по ID, новые строки остаются
  на английском до обновления перевода в каталоге.
- Скорость и доступность зависят от GitHub Pages/сети; клиенты кэшируют индекс и переводы.
- Каталог — пользовательские переводы; названия игр и достижений принадлежат правообладателям.
  Не публикуйте оригинальные тексты и файлы игр.


## Каталог v2: команды и варианты

- Структура: `teams/<profile_id>/profile.json` (команда, язык, `created_at`, правила/глоссарий,
  лицензия) и `teams/<profile_id>/games/<appid>.json` (только переведённые строки, `profile_id`,
  `team`, `entries`). В `index.json` есть `profiles` и `entries` с `profile_id`.
- Приоритет выбора в клиентах: выбор на странице игры → команда по умолчанию → установленный
  вариант (`%LOCALAPPDATA%\AchLocalizer\installed.json`) → первый профиль по `created_at`.
  Специальное значение `__original__`/`Оригинал` означает «не применять перевод».
- Установка: `achloc catalog-install <appid> --profile <profile_id>` и
  `achloc catalog-sync --profile <profile_id>`; после установки пишется манифест `installed.json`.
- Библиотека команды: один `library.json` (`achlocalizer-library`) на все игры команды, только
  переведённые/изменённые строки. Команды: `library-init`, `library-status`, `library-set`,
  `library-export`, `library-publish`.
