# Автоматизация и пакетная обработка

Инструмент рассчитан на сценарии «много игр, много переводчиков, скрипты и CI». Жёсткой привязки к Weblate, Google Sheets или какому-либо AI-сервису нет: на вход и выход идут обычные файлы (CSV/JSON/YAML) и JSON-ответы CLI.

## 1. Разделение данных

| Слой | Где лежит | Кто меняет |
|---|---|---|
| Исходные схемы Steam | `Steam\appcache\stats\UserGameStatsSchema_<id>.bin` (только чтение) и их копии в `original_dir` | Steam / копируется вручную |
| Проект (рабочее состояние) | `projects\<app_id>.json` (формат `achlocievement-localization`) | `extract` / `import` / GUI |
| Переводы для переводчиков | `export\<app_id>.<ext>` (CSV flat/wide, JSON, YAML) или файлы от сторонних инструментов | переводчик / CAT-система |
| Собранные схемы | `built\UserGameStatsSchema_<id>.bin` + `batch_summary.json` | `build` / `batch-build` / `apply -o` |
| Резервные копии | `%LOCALAPPDATA%\AchLocalizer\backups\<app_id>\<backup_id>\` | `install` / `restore` |

Рекомендуемая раскладка рабочей папки:

```
work/
├─ originals/      UserGameStatsSchema_620.bin, ...   (копии оригиналов; НЕ appcache)
├─ projects/       620.json, 440.json, ...
├─ translations/   620_ru.csv, ...
└─ built/          UserGameStatsSchema_620.bin, ..., batch_summary.json
```

С такой раскладкой `batch-build` работает без доступа к Steam (`--original-dir originals`), а `batch-extract` — по явному списку `--app-ids` или `--all` с `--steam`.

## 2. Машиночитаемый вывод

Каждая команда поддерживает `--json`. Общие поля: `ok` (bool), `command`; при ошибке — `error`. Код возврата 0/1/2. Это позволяет строить конвейеры:

```powershell
$r = achloc extract 620 -o projects\620.json --json | ConvertFrom-Json
if (-not $r.ok) { throw "extract failed" }
$r.stats | Format-List
```

```python
import json, subprocess, sys

def run(*args: str) -> dict:
    p = subprocess.run(["achloc", *args, "--json"], capture_output=True, text=True, encoding="utf-8")
    data = json.loads(p.stdout)
    if p.returncode != 0 or not data.get("ok"):
        raise RuntimeError(data.get("error") or data.get("errors") or p.stdout[-500:])
    return data

# один шаг: сторонний CSV → собранный файл
res = run("apply", "originals\\UserGameStatsSchema_620.bin", "translations\\620_ru.csv", "-o", "built\\UserGameStatsSchema_620.bin")
print("изменено полей:", res["report"]["changed"], "проверка:", res["report"]["verification"]["ok"])
```

## 3. Пакетное извлечение

```powershell
# все игры, у которых в кэше есть достижения; плоские CSV для переводчиков
achloc batch-extract --all --out export\csv --format csv --layout flat

# явный список игр, JSON-проекты для последующей сборки, широкие CSV
achloc batch-extract --app-ids 620,440,730 --out work\projects --format json --target-language russian
```

Результат `batch-extract` (JSON и `batch_summary.json`):

```json
{
  "ok": true,
  "command": "batch-extract",
  "out": "...",
  "summary_file": "...\\batch_summary.json",
  "count": 2, "succeeded": 2, "failed": 0,
  "results": [
    {"app_id": "620", "name": "Portal 2", "schema": "...", "ok": true,
     "stats": {"achievements": 51, "fields_total": 104, "fields_translated": 104, "fields_untranslated": 0},
     "output": "...\\620_Portal 2.csv", "format": "csv"},
    {"app_id": "999777", "name": "Без достижений", "ok": true, "stats": {...}, "skipped": "no_achievements", "output": null}
  ]
}
```

Игры без достижений не считаются ошибкой (`skipped: no_achievements`). Ошибка на одной игре не прерывает обработку остальных, но итоговый `ok` становится `false`, а код возврата — 1.

## 4. Пакетная сборка

```powershell
achloc batch-build --projects work\projects --out work\built --original-dir work\originals --json
```

- Находит проекты рекурсивно (`*.json` с `format: achlocievement-localization` или `items` + `app_id`); посторонние JSON и файлы сводок пропускаются.
- Для каждого проекта ищет оригинал (имя схемы из проекта / `UserGameStatsSchema_<app_id>.bin` в `--original-dir`, затем `schema_path`, папка проекта, Steam).
- Собранный файл называется как оригинал (или `UserGameStatsSchema_<app_id>.bin`); каждый файл перечитывается и проверяется.
- В `--out` пишется `batch_summary.json`: `count`, `succeeded`, `failed`, `results[]` (`project`, `app_id`, `gamename`, `original`, `output`, `ok`, `changed`, `identical_to_original`, `output_verification`, `report`/`error`).

## 5. Сценарий с Weblate (или любым CAT-инструментом)

1. `achloc extract <app_id> -o project.json` и `achloc export project.json -o ru.csv --layout flat`.
2. В Weblate (или другой системе) CSV импортируется как таблица; колонка `translation` — переводимый текст, `original` — исходник, `key` + `field` + `internal_id` — стабильные идентификаторы, `status`/`changed` — вспомогательные. Никаких особых плагинов не требуется.
3. Заполненный файл (пусть даже с другим разделителем, в cp1251, с переставленными строками и лишними колонками) возвращается: `achloc import project.json ru.csv`.
4. Сборка/установка: `achloc build project.json -o built.bin` или `achloc install project.json`.

Почему это устойчиво:

- строки сопоставляются по `key` / `internal_id` / уникальному `api_name`, поэтому перестановка строк, удаление части строк (частичный перевод), переименованные колонки-синонимы не ломают импорт;
- пустые ячейки никогда не затирают уже переведённый текст;
- дубликаты и конфликты не «побеждают» случайно: первое непустое значение сохраняется, конфликт попадает в отчёт `conflicts`;
- неизвестные ID и расхождения оригинального текста перечисляются в `unknown` и `original_mismatches` — их можно отфильтровать и вернуть переводчику;
- `--dry-run` показывает, что было бы применено, без сохранения проекта.

Обратный сценарий «перевод уже есть в CSV от SteamAchievementLocalizer»:

- переводной CSV `key,english,translation,<context>` (ключи `<API>_opis` — описания) импортируется напрямую (`achloc apply <schema> sal.csv -o out.bin` или `import`);
- полная таблица SAL с колонкой `russian` (и другими языками) тоже читается: берётся колонка целевого языка;
- если в SAL-совместимом файле нет колонки целевого языка, команда сообщает понятную ошибку со списком колонок.

## 6. Сторонние таблицы

Импорт CSV принимает:

- кодировки UTF-8 (с BOM и без), cp1251, cp1252/Latin-1, UTF-16 с BOM;
- разделители `,`, `;`, tab, `|`;
- заголовки в любом регистре, с пробелами/дефисами (`API Name`, `title-translation`), русские синонимы (`ID`, `Оригинал`, `Перевод`, `Поле`);
- колонки в любом порядке, лишние колонки, короткие строки;
- три раскладки: плоская (`field` + `key`/`api_name`/`internal_id` + `translation`), широкая (`key` + `title_translation`/`description_translation` или просто `title`/`description`), SAL (`key` + `translation` или колонка с именем языка; суффикс `_opis`).

Минимальный CSV, который достаточно дать переводчику:

```csv
key,original,translation
ACH_FIRST_STEP,First Step,Первый шаг
ACH_FIRST_STEP_opis,Complete the tutorial chapter.,Пройдите обучающую главу.
```

(Он будет прочитан как SAL-раскладка; в плоской раскладке те же данные выглядят как `key,field,original,translation`.)

## 7. CI-пример (PowerShell)

```powershell
$ErrorActionPreference = "Stop"
pip install -e .
python -m pytest
# все проекты из work\projects собираются в work\built без доступа к Steam
achloc batch-build --projects work\projects --out work\built --original-dir work\originals --json | Tee-Object work\built\last_run.json
if ($LASTEXITCODE -ne 0) { throw "batch-build failed" }
# проверка, что в собранных файлах изменился только русский язык
Get-ChildItem work\built\UserGameStatsSchema_*.bin | ForEach-Object {
    $orig = Join-Path work\originals $_.Name
    $d = achloc diff $orig $_.FullName --json | ConvertFrom-Json
    if (-not $d.ok) { throw "diff failed: $_" }
    $bad = $d.changed | Where-Object { $_.language -ne "russian" }
    if ($bad) { throw "unexpected language changes in $_" }
}
```

## 8. Ограничения автоматизации

- `apply --install` / `install` меняют файл на диске — не запускайте их параллельно для одного App ID и не устанавливайте в `appcache\stats` во время обновления игры (установка сама откажется, если файл изменится между копированием и записью).
- `batch-extract`/`batch-build` пишут файлы в указанные папки; при совпадении имён (`<app_id>_<gamename>.<ext>`, `UserGameStatsSchema_<app_id>.bin`) файлы перезаписываются.
- `--json` предполагает, что stdout читается как один JSON-документ; диагностические сообщения Python (например, предупреждения библиотек) идут в stderr.
