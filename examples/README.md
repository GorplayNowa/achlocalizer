# Примеры

В репозиторий включён только синтетический набор (без данных реальных игр). Полные переводы
реальных игр публикуются в репозитории каталога.

Пересоздать набор:

```powershell
python scripts\make_examples.py --skip-real
```

## `synthetic/` — анонимизированная игра «Clockwork Citadel» (App ID 999001)

Схема сгенерирована `tests/helpers.py` и не содержит данных реальных игр. Специально включает краевые случаи:

- ё/Ё, кавычки «», тире, эмодзи, переносы строк, длинные тексты (>300 байт);
- пустое описание (`ACH_EMPTY_DESC`), скрытые достижения (`hidden` 0/1/2);
- несколько языков (english, german, french, schinese, russian, italian, spanish);
- русский уже есть в части достижений и в названии группы «Основы»;
- «мусорное» значение `INT32 = 1337` в русском слоте `ACH_JUNK_VALUE`;
- не-UTF-8 строка cp1252 (`italian = Besch\xfctzerinstinkt` в `ACH_LEGACY_NOTES`) и `WIDESTRING`-значение (`spanish`);
- группы достижений (`groups`), дополнительная статистика (`INT`, `FLOAT`), неизвестные корневые поля всех типов (STRING, INT32, UINT64, COLOR, FLOAT32).

| Файл | Что это |
|---|---|
| `UserGameStatsSchema_999001.bin` | исходная синтетическая схема |
| `UserGameStatsSchema_999002.bin` | схема с legacy-полями (обычная строка вместо языковой карты) |
| `project_999001_ru.json` | проект с частичным русским переводом (5 изменённых элементов, 9 полей) |
| `translation_999001_ru.csv` | плоская таблица для переводчиков (UTF-8 BOM) |
| `translation_999001_ru_wide.csv` | широкая таблица (по строке на достижение) |
| `translation_999001_ru.yaml` | YAML-версия проекта |
| `UserGameStatsSchema_999001_ru.bin` | собранный и проверенный результат сборки проекта |

Примеры команд:

```powershell
achloc info examples\synthetic\UserGameStatsSchema_999001.bin
achloc validate examples\synthetic\UserGameStatsSchema_999001_ru.bin
achloc diff examples\synthetic\UserGameStatsSchema_999001.bin examples\synthetic\UserGameStatsSchema_999001_ru.bin

# Собрать проект заново (схема ищется рядом с проектом; оригинал не изменяется)
achloc build examples\synthetic\project_999001_ru.json -o "$env:TEMP\citadel_ru.bin"

# Импортировать CSV в копию проекта (dry-run, затем по-настоящему)
Copy-Item examples\synthetic\project_999001_ru.json "$env:TEMP\proj.json"
achloc import "$env:TEMP\proj.json" examples\synthetic\translation_999001_ru_wide.csv --dry-run
achloc import "$env:TEMP\proj.json" examples\synthetic\translation_999001_ru_wide.csv

# Один шаг: схема + CSV → отдельный файл
achloc apply examples\synthetic\UserGameStatsSchema_999001.bin examples\synthetic\translation_999001_ru.csv -o "$env:TEMP\citadel_apply.bin"

# Legacy-схема: импорт перевода для ACH_LEGACY_ONE пропускается с предупреждением
# (для преобразования legacy-строки в языковую карту нужен явный --convert-legacy)
```
