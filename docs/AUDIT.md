# AUDIT.md — технический аудит экосистемы AchLocalizer

Дата: 2026-12-18. Аудит проведён по исходному коду трёх репозиториев (не только по README), с
локальными и живыми проверками там, где они безопасны.

## 1. Архитектура и зависимости

```
achlocalizer (engine)
  core/kv.py, schema.py, backup.py, ed25519.py
  formats/ (csv/json/yaml + pofmt.py, weblate_api.py)
  localization/project.py
  steam/ (discovery, control, autoinstall, guard)
  cli/main.py, ui/ (PySide6), catalog.py (клиент каталога v1)
        │  HTTP(GitHub Pages), Ed25519+SHA-256
        ▼
achlocalizer-catalog (данные + подпись + Pages)
        │  catalog/v1/index.json(.sig) + games/<appid>/<lang>.json
        ▼
achlocalizer-integrations (потребители)
  extension/ (Chrome/Edge/Firefox MV3)
  millennium/ (Lua backend + TS/React frontend, Starlight)
```

Циклических зависимостей нет: движок не импортирует интеграции, интеграции не импортируют движок,
каталог — только данные/JSON. Формат v1 (`achlocalizer-catalog` / `achlocalizer-translation`)
сохранён; клиенты проверяют Ed25519-подпись `index.json.sig` (публичный ключ
`aa2121d0…ad970`) и SHA-256 файлов переводов. Приватный ключ — только в GitHub Environment secret
`release-signing` и локальном `.secrets/`.

## 2. Найденные проблемы и исправления

| # | Критичность | Где | Проблема | Последствие | Исправление |
|---|---|---|---|---|---|
| 1 | **Критическая** | `steam/guard.py` | Хранитель восстанавливал сохранённый `.bin` при любом изменении SHA-256 | После обновления игры старая схема затирала новую (потеря новых достижений/исправлений) | `schema_manifest`/`compare_schema_manifests`: сравнение API ID, исходных текстов (все не-target языки), групп, статистики, версии, gamename; при несовпадении — `stale_schema`, файл не трогается, `stale-report.json` + `proposed.bin`, пауза до нового анализа; `--apply-transfer` применяет перенос и перебазирует baseline. Нечитаемая схема не перезаписывается. |
| 2 | **Критическая** | `steam/control.py` | `set_steam_offline_preference` делал regex-замену по всему `loginusers.vdf` | Менялись настройки **всех** Steam-аккаунтов; неизвестная структура могла быть повреждена | Span-aware VDF-парсер; выбор аккаунта по `--account` (SteamID/AccountName/PersonaName) или однозначному `MostRecent=1`/единственному аккаунту; при неоднозначности — отказ без изменений; правка только выбранного аккаунта, остальные байты не меняются; бэкап, fsync, проверка повторным разбором, автооткат, `restore_loginusers_backup` + CLI `--restore-loginusers`. |
| 3 | **Критическая** | `extension/content.js`, `catalog-core.js` | Глобальная карта «английская строка → перевод» | Два достижения с одинаковым английским названием получали один перевод/конфликт; замена могла задеть посторонний текст | Привязка каждой DOM-строки к одному `api_name` (описание + `icon_achieved`/`icon_unachieved`); заменяются только узлы внутри привязанной строки; неоднозначные строки пропускаются с логом; тест с одинаковым названием и разными переводами; SPA/повторный рендер через observer; новая страница `/achievements/<appid>` (window.SSR через `page-bridge.js`, ожидание гидратации). |
| 4 | **Высокая** | `millennium/backend/main.lua` | Патч ловил только один парсер `GetGameAchievements` (`tkt`); второй (`GZn`) не переводился | Библиотека Steam показывала английский текст | Два патча для `tkt` (`groups:Object.values(i)`) и `GZn` (`groups:Object.values(r)`, `schema_hash:0`); проверка на реальном `chunk~*.js` (2 парсера) и `node --check` пропатченного файла; fail-safe при изменении Steam. |
| 5 | **Высокая** | `millennium/frontend/index.tsx` | TypeScript-check находил отсутствие `icon` у плагина (runtime работал) | Возможные ошибки типов при обновлении Starlight | Добавлен `icon`, `typescript@5.7.3`, `npm run typecheck` проходит. |
| 6 | **Высокая** | Каталог/CI | Не было автоматического CI у интеграций, релизов; у движка не было release workflow, Python 3.10/Linux проверок | Регрессии и ручные сборки | `ci.yml`/`release.yml` для движка и интеграций; `scripts/package_release.ps1`; SHA256SUMS; релизы по тегам `v*`; тесты до релиза. |
| 7 | **Высокая** | Движок | Не было Weblate-адаптера | Невозможна совместная работа переводчиков через Weblate | `formats/pofmt.py` (bilingual Gettext PO, `msgctxt` стабильные ID, контекст, языковая карта ru/uk/de/…, импорт с проверкой App ID/языка, сохранение существующих переводов), `formats/weblate_api.py` (GET/POST file endpoint, токен только из `WEBLATE_TOKEN`), CLI `weblate-export/import/pull/push`, тесты. |
| 8 | Средняя | Каталог | Риск перезаписи утверждённых переводов, XSS/спуфинг в тексте | Подмена перевода, внедрение разметки, фишинг | Уже внедрены две ветки `community`/`release`, CODEOWNERS, branch protection, environment `release-signing`, Ed25519-подпись, модерация (HTML/javascript:/data:/bidi/control/длины), SHA-256. Аудит подтвердил соответствие ключей и подписи. |
| 9 | Средняя | Движок | Тесты guard использовали синтетические «другие байты» (невалидную схему/изменённый gamename) | Не проверяли реальное поведение при обновлении игры | Тесты переписаны на реальные переводы `apply_translations`; добавлены тесты нового достижения, удаления, изменения исходника, версии, статистики, групп, паузы, transfer, unreadable, CLI apply-transfer. |
| 10 | Средняя | Документация | README/гайды не покрывали установку без Python, Weblate, диагностику, релизы; у каталога устарело описание ветки `main` | Пользователь не знал, что делать | Добавлены `docs/install.md`, `docs/weblate.md`, `docs/release-notes.md`, 10 гайдов в `docs/guides/`, обновлены README всех репозиториев; release notes интеграций. |

## 3. Что проверено фактически

- `python -m pytest`: **167 passed, 1 skipped** (168 тестов; skip — полный корпус 1254 схем,
  требуется установленный Steam). Тесты включают парсер/сборку/резервные копии/установку/откат,
  guard stale/transfer, loginusers multi-account, Weblate PO/API (mock), каталог/подпись/модерацию.
- Полный корпус ранее: 1254/1254 схем побайтово без потерь; тесты `test_build_roundtrip.py`
  и `test_real_corpus.py` сохранены.
- Node-тесты расширения: `core.test.cjs`, `content.test.cjs`; Millennium: `catalog.test.mjs`,
  `check_backend.py` (моки Lua + патч на реальном `chunk~5ad53110ba.js`), `npm run typecheck`,
  `npm run build` (Starlight).
- Живые проверки: плагин Millennium в Steam 3.7.0 и расширение в Edge 159 против подписанного
  публичного каталога — русские достижения Niko отображаются. После переделки DOM-привязки
  расширение повторно проверено (7/7 достижений, 0 неоднозначных).
- GitHub Actions (все зелёные на финальных коммитах): движок CI (Windows 3.10/3.12, Linux core, GUI smoke), каталог Catalog (release: validate → sign → Pages deploy; community: validate), интеграции CI (JS/Lua/сборка расширения и Millennium).
- Релизы опубликованы workflow по тегам: движок `v1.0.0` и `v1.1.0` (GUI/CLI/Guard/доки + SHA256SUMS; в v1.1.0 — GUI-публикация в каталог и импорт текущей локализации), интеграции `v0.1.0` и `v0.1.1` (Chrome/Edge, Firefox, Millennium + SHA256SUMS; в v0.1.1 — поддержка страниц достижений в профилях Steam Community). Подробности — `FINAL_REPORT.md`.

## 4. Риски совместимости и остаточные ограничения

- Steam UI (`chunk~*.js`) и `loginusers.vdf` — внутренние форматы; при обновлении Steam патч плагина
  может перестать совпадать (fail-safe: перевод не применяется, клиент работает) или VDF-парсер
  вернёт понятную ошибку без изменения файла.
- Сборки Windows **не подписаны** (нет сертификата code signing): возможны предупреждения SmartScreen
  и ложные срабатывания антивирусов; SHA-256 публикуются, подпись — задача владельца на будущее.
- Автономный режим/офлайн-настройка меняет Steam только по явному согласию (`--offline`,
  `--force-offline`); в этом аудите реальный `loginusers.vdf`/схемы Steam не изменялись.
- Внутриигровой оверлей Shift+Tab с плагином Millennium не проверялся (файловый модуль + хранитель
  остаётся гарантированным способом).
- Реальный Firefox и реальный Weblate не проверялись: Firefox-манифест собирается и проверяется
  синтаксически, Weblate API — только моками; production Weblate не затрагивался.
- Linux: в CI проверяется только кроссплатформенное ядро; GUI/Windows-специфичные механизмы —
  только Windows.
