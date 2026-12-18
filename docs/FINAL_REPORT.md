# FINAL_REPORT.md — итоговый отчёт аудита и развития AchLocalizer

Дата: 2026-12-18. Репозитории: `achlocalizer`, `achlocalizer-catalog`, `achlocalizer-integrations`.

## 1. Что исправлено

### Безопасность Steam и хранитель (`achlocalizer`)
- **Защита от устаревших схем.** Хранитель больше не восстанавливает старый перевод при любом
  изменении SHA-256. Он строит структурный манифест (`schema_manifest`): API ID, исходные тексты
  (все не-target языки), локации `stats/.../bits/...`, `hidden`, группы, статистика, версия, gamename.
  - совпадение структуры/исходников → безопасное восстановление перевода (с проверкой, что файл не
    изменился между проверкой и записью);
  - новая/изменённая схема → восстановление **останавливается**, новая схема остаётся на диске,
    сохраняется `incoming-*.bin`, `stale-report.json` с перечнем новых/удалённых/изменённых
    достижений, версией, статистикой, группами;
  - `proposed.bin` — безопасный перенос переводов по стабильным ID (переносятся только поля с
    неизменённым исходным текстом; новые достижения остаются на языке оригинала; удалённые
    отбрасываются; изменённые исходники пропускаются и перечисляются);
  - повторные циклы не спамят: пауза для того же incoming SHA-256;
  - `achloc guard --apply-transfer <appid>` применяет `proposed.bin` через `install_schema`
    (бэкап/атомарная запись/проверка/откат), перебазирует baseline на новую схему и очищает отчёт;
  - нечитаемый/частично записанный файл никогда не перезаписывается.
- **`loginusers.vdf`.** Вместо глобальной regex-замены — span-aware VDF-парсер. Аккаунт выбирается
  явно (`--account` = SteamID64 / AccountName / PersonaName) или однозначно по `MostRecent=1`
  (или единственный аккаунт). При неоднозначности — отказ без изменений. Меняются только поля
  выбранного аккаунта (`WantsOfflineMode`, `SkipOfflineModeWarning`), остальные аккаунты и
  неизвестные поля сохраняются побайтово, CRLF сохраняется, делается бэкап с fsync, запись
  атомарная, результат проверяется повторным разбором; при ошибке — автооткат. Добавлена
  `restore_loginusers_backup` и CLI `achloc guard --restore-loginusers <backup.vdf> --steam ...`.
- **Общая безопасность установки.** Проверены и сохранены: атомарная запись с fsync, проверка
  неизменности между бэкапом и записью, SHA-256, перечитывание и разбор, автооткат; добавлена
  проверка разбираемости сохранённого `built` перед восстановлением и guard-запись baseline
  (`original.bin`, `structure.json`, `translations.json`).

### Расширение браузера (`achlocalizer-integrations/extension`)
- Замена глобальной карты строк на **привязку конкретной DOM-строки достижения к `api_name`**:
  по описанию и иконкам (`icon_achieved`/`icon_unachieved` из SSR), с проверкой уникальности.
  Неоднозначные строки не заменяются и логируются. Тест с двумя достижениями с одинаковым
  английским названием и разными переводами добавлен и проходит.
- В версии 0.1.1 добавлена поддержка страниц достижений в профилях `/id/<name>/achievements/<appid>` и `/profiles/<id>/achievements/<appid>` (раньше матчились только `/achievements/<appid>`, `/stats/*` и старые страницы статистики).
- Новая страница Steam Community `/achievements/<appid>`: `page-bridge.js` в MAIN world передаёт
  `window.SSR` (после удаления `#valve-ssr-data` при гидратации), ожидание гидратации, наблюдатель
  React/SPA, без повторной замены уже переведённого текста.
- Проверка Ed25519-подписи официального каталога через встроенный tweetnacl + SHA-256 переводов;
  для локальных/пользовательских зеркал подпись проверяется при наличии.

### Плагин Millennium (`achlocalizer-integrations/millennium`)
- Патч обоих парсеров `GetGameAchievements` (`tkt` с `groups:Object.values(i)` и `GZn` с
  `groups:Object.values(r)`, `schema_hash:0`); проверка на реальном `chunk~*.js` и `node --check`.
- Проверка подписи Ed25519 через tweetnacl + SHA-256; typecheck (`typescript@5.7.3`), добавлен
  `icon` плагина; безопасное поведение при несовпадении шаблона/структуры (исходный объект не
  мутируется, без повторных попыток). Диагностика совместимости описана в README.

### Каталог (`achlocalizer-catalog`)
- Подтверждены и сохранены: ветки `release` (защищена PR+CODEOWNERS+review+validate, запрет
  force-push/удаления) и `community`; environment `release-signing` (секрет только для release) и
  `github-pages` (деплой только с release); Ed25519-подпись индекса в CI, публикация `.sig`/`.pub`;
  модерация (control/bidi/invisible, HTML, javascript:/data:, лимиты длины); SHA-256.
- Обновлена документация: ветка `community`/`release`, обновление после патча игры, публикация.

### Weblate (`achlocalizer`)
- Новый адаптер `formats/pofmt.py`: bilingual Gettext PO, стабильные ID в `msgctxt`
  (`achievement/<KEY>/title|description`, `group/<ID>/title`), `msgid` = исходный английский,
  `msgstr` = перевод, контекст в комментариях, заголовки App ID/языков.
- Импорт: проверка App ID и языка (ошибка при несовпадении; `--force-language` осознанно),
  перестановка строк не важна, пустой `msgstr` не стирает перевод, отсутствующие в PO строки не
  удаляются, неизвестные ID и расхождения исходника перечисляются в отчёте, частичные переводы
  сохраняются.
- Языковая карта Weblate↔Steam: `ru→russian`, `uk→ukrainian`, `de→german`, `pt_BR→brazilian`,
  `zh_CN→schinese`, `ko→koreana` и др.; не только русский.
- CLI: `weblate-export`, `weblate-import`, `weblate-pull`, `weblate-push` (API endpoints
  `/api/translations/<project>/<component>/<language>/file/`, токен только из `WEBLATE_TOKEN`,
  метод `translate` по умолчанию). Документация: `docs/weblate.md`, пример конфигурации
  `docs/weblate-component.example.json`. Production Weblate не затрагивался.

### Документация и UX
- README всех трёх репозиториев обновлены (назначение, возможности, установка, загрузки,
  совместимость, ограничения, лицензия).
- Добавлены `docs/install.md`, `docs/weblate.md`, `docs/release-notes.md`, 10 русских гайдов в
  `docs/guides/` (установка, первая локализация, установка перевода, CLI, Weblate, публикация в
  каталог, расширение, Millennium, восстановление, диагностика), `docs/AUDIT.md`, `FINAL_REPORT.md`.
- Внешний вид GUI не менялся (сохранена дизайн-система); добавлены предупреждения/отчёты guard и
  явные сообщения об ошибках/code return для новых сценариев.

## 2. Что добавлено

- `core/ed25519.py` (RFC 8032 sign/verify) + проверка подписи в `CatalogClient`, расширении и плагине.
- `steam/control.py`: VDF-парсер loginusers, выбор аккаунта, восстановление из бэкапа.
- `steam/guard.py`: структурный манифест, сравнение схем, stale-отчёт, `proposed.bin`,
  `apply_stale_transfer`; CLI `guard --apply-transfer`, `--account`, `--restore-loginusers`.
- `formats/pofmt.py`, `formats/weblate_api.py`, CLI Weblate, тесты `tests/test_weblate.py`.
- CI: `.github/workflows/ci.yml` (движок: Windows 3.10/3.12, Linux core, GUI smoke;
  интеграции: JS/TS/Lua/сборки extension+Millennium), релизы `.github/workflows/release.yml`
  (по тегам `v*`), `scripts/package_release.ps1`, `RELEASE_NOTES.md` интеграций.
- Контент-модерация в валидаторах движка и каталога; тесты на XSS/спуфинг/длины.
- 15 новых/обновлённых тестов guard/loginusers, 7 тестов Weblate, 2 теста подписи/модерации,
  тест одинаковых названий в расширении; всего **168 тестов** (167 passed, 1 skipped).

## 3. Какие тесты и сборки реально выполнены

- `python -m pytest` (локально, Windows, Python 3.12): **167 passed, 1 skipped**.
- Node-тесты расширения: `core.test.cjs`, `content.test.cjs` — OK; live Edge 159 (headless,
  распакованное расширение) против подписанного каталога: 7/7 достижений, неоднозначных 0.
- Millennium: `npm ci`, `npm run prepare`, `npm run typecheck` — OK; `npm run build` (Starlight) —
  OK; `catalog.test.mjs` — OK; `check_backend.py` (lupa + реальный Steam chunk) — OK; живой Steam
  3.7.0: русские достижения Niko отображаются, `[AchLocalizer] Загружено переводов: 1 (russian)`.
- Windows EXE собраны локально `scripts/build_exe.ps1`: `dist/achloc/achloc.exe` (~20 МБ),
  `dist/AchLocalizer/AchLocalizer.exe` (~116 МБ), `dist/AchLocalizer-Guard/AchLocalizer-Guard.exe`
  (~18,5 МБ); smoke CLI/Guard/GUI — код 0.
- GitHub Actions: CI движка зелёный на Windows 3.10/3.12, Linux core и GUI smoke; CI интеграций зелёный
  (JS/Lua/сборки расширения и плагина). Release workflow успешно собрал и опубликовал релизы по тегам `v1.0.0`/`v1.1.0` и `v0.1.0`/`v0.1.1`.

## 4. Где опубликованы релизы

- Движок v1.1.0: https://github.com/GorplayNowa/achlocalizer/releases/tag/v1.1.0 — добавлены меню «Каталог»: «Опубликовать в каталог…» и «Импортировать текущую локализацию…» (см. `docs/release-notes.md`).
- Движок v1.0.0: https://github.com/GorplayNowa/achlocalizer/releases/tag/v1.0.0 — ассеты
  `achlocalizer-v1.0.0-windows-gui-x64.zip`, `...-windows-cli-x64.zip`, `...-windows-guard-x64.zip`,
  `...-docs-and-examples.zip`, `SHA256SUMS.txt`.
- Интеграции v0.1.1: https://github.com/GorplayNowa/achlocalizer-integrations/releases/tag/v0.1.1 —
  исправление расширения (поддержка страниц достижений в профилях `/id/<name>/achievements/<appid>`
  и `/profiles/<id>/achievements/<appid>`), архивы Chrome/Edge, Firefox, Millennium и `SHA256SUMS.txt`.
- Интеграции v0.1.0: https://github.com/GorplayNowa/achlocalizer-integrations/releases/tag/v0.1.0 — ассеты
  `achlocalizer-extension-chrome-v0.1.0.zip`, `achlocalizer-extension-firefox-v0.1.0.zip`,
  `achlocalizer-millennium-v0.1.0.zip`, `SHA256SUMS.txt`.
- Каталог (GitHub Pages): https://gorplaynowa.github.io/achlocalizer-catalog/v1/index.json
  и подпись `.sig`. Отдельный GitHub Release каталога не создавался (каталог версионируется коммитами
  в `release`; релизные артефакты — подписанный Pages-каталог).

## 5. Что осталось неподтверждённым / требует ручного участия владельца

- **Подпись Windows-приложений** отсутствует: нужен сертификат code signing и настройка signing в
  release workflow; сейчас только SHA256SUMS и предупреждение в документации. Антивирусные ложные
  срабатывания возможны (PyInstaller); автоматическая проверка антивирусами не выполнялась.
- **Проверка кодировки CLI:** добавлен тест с `PYTHONIOENCODING=cp1252`; вывод принудительно переводится в UTF-8,
  чтобы русские сообщения не падали на en-US Windows.
- **Реальный Firefox** (128+) и **Chrome/Edge** (кроме Edge Chromium) не запускались вживую;
  манифесты собираются, JS проверяется синтаксически, Chromium-путь протестирован в Edge.
- **Weblate production** не настраивался и не вызывался (по условию); API проверен только моками,
  Git workflow требует создания компонента владельцем по `docs/weblate.md`.
- **Реальный `loginusers.vdf`/Steam-аккаунт** в этом аудите не изменялись (требование согласия);
  новый VDF-парсер проверен тестами на копиях, включая несколько аккаунтов.
- **Внутриигровой оверлей Shift+Tab** с плагином Millennium не проверялся; файловый модуль +
  хранитель остаётся гарантированным путём для оверлея.
- **Linux GUI** в CI не запускается (проверяется только кроссплатформенное ядро); кроссплатформенность
  GUI/Windows-механизмов не заявляется.
- **Каталог**: доверенные авторы, кроме @GorplayNowa, не добавлялись; при добавлении нужно обновить
  `MAINTAINERS.md`/CODEOWNERS и решить вопрос `enforce_admins`.

## 6. Ограничения, которые сохраняются

- Steam остаётся внешним нестабильным API: `-offlinemode`/`WantsOfflineMode`, `loginusers.vdf` и
  JS-чанки Steam могут измениться; инструменты спроектированы fail-safe (не ломать клиент, не
  перезаписывать непонятные/новые схемы).
- При онлайн-запуске Steam может перезаписывать `appcache/stats`; для гарантии используйте хранитель
  и/или `--offline`; автономный режим ограничивает онлайн-функции Steam.
- Каталог официально подписан, но пользовательские/локальные зеркала без подписи допустимы только
  вне официального URL; подпись защищает от подмены, но не заменяет ревью переводов.
