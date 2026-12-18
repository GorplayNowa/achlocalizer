# Работа с Weblate

AchLocalizer экспортирует проект в **Gettext PO** (bilingual gettext, официально поддерживаемый Weblate формат) и импортирует переводы обратно. В PO используются стабильные идентификаторы в `msgctxt`:

| Что | Стабильный ID |
|---|---|
| Название достижения | `achievement/<KEY>/title` |
| Описание достижения | `achievement/<KEY>/description` |
| Название группы | `group/<GROUP_ID>/title` |

`msgid` содержит исходный английский текст, `msgstr` — перевод. Комментарий `#. context:` даёт контекст для переводчика. Привязка только к ID, а не к порядку строк или тексту.

## Цикл
```powershell
# 1. Извлечь проект из локальной схемы Steam
achloc extract 925950 -o project_925950_ru.json

# 2. Экспортировать PO для Weblate (язык Weblate определяется автоматически: russian -> ru)
achloc weblate-export project_925950_ru.json -o po/ru.po

# 3. (Переводчики работают в Weblate/Git; строки могут быть перемешаны, часть — пустой)
#    Получить обновлённый файл: git pull или API
achloc weblate-pull myproject achievement-925950 --lang ru -o po/ru.po
#    или если файл уже скачан/закоммичен:
achloc weblate-import project_925950_ru.json po/ru.po
```

4. Проверить проект и собрать/установить перевод:
```powershell
achloc build project_925950_ru.json -o UserGameStatsSchema_925950_ru.bin
achloc install project_925950_ru.json
```
`weblate-import` сохраняет ранее существующие переводы: пустой `msgstr` ничего не стирает, отсутствующие в PO строки не удаляются, неизвестные ID пропускаются и перечисляются в отчёте. Расхождение `msgid` с исходным текстом проекта фиксируется в `original_mismatches`, перевод применяется по стабильному ID. Несовпадение App ID или языка — ошибка импорта (язык можно осознанно переопределить `--force-language`).

## Языки
Поддерживаются коды Weblate ↔ Steam: `ru→russian`, `uk→ukrainian`, `de→german`, `fr→french`, `es→spanish`, `pt→portuguese`, `pt-BR→brazilian`, `zh-CN→schinese`, `zh-TW→tchinese`, `ko→koreana`, `ja→japanese`, `pl→polish` и другие (см. `formats/pofmt.py`). Экспорт проекта с `target_language=german` автоматически ставит `Language: de`.

## Компонент Weblate (стандартный Git workflow)
Рекомендуемая структура репозитория локализаций:
```
po/ru.po                    # bilingual PO, экспортируется AchLocalizer
po/de.po
projects/925950_ru.json     # проект AchLocalizer (или хранится отдельно)
```
В Weblate создайте проект и компонент:
- **File format:** GNU gettext PO (bilingual, API id `po`);
- **File mask:** `po/*.po`;
- **Monolingual base language file:** пусто;
- **Template for new translations:** `po/messages.pot` (опционально; файл можно сделать из PO с пустыми `msgstr`);
- **Source language:** English;
- **Repository:** ваш Git-репозиторий локализаций; синхронизация — стандартный pull/push Weblate.
Новые языки можно добавлять через Weblate (новая транслитерация/файл) или экспортировав `achloc weblate-export project.json --weblate-language de -o po/de.po`.

Пример параметров компонента (для API/UI; проверьте поля в вашей версии Weblate):
```json
{
  "name": "Here Comes Niko! achievements",
  "slug": "here-comes-niko-925950",
  "file_format": "po",
  "filemask": "po/*.po",
  "template": "po/messages.pot",
  "source_language": "en",
  "new_lang": "add",
  "repo": "https://github.com/GorplayNowa/achlocalizer-translations-example",
  "branch": "main",
  "push_on_commit": true,
  "merge_style": "rebase"
}
```

## API Weblate (опционально)
Токен передаётся **только** через переменные окружения (не в аргументах/файлах):
```powershell
$env:WEBLATE_URL = "https://weblate.example.org"
$env:WEBLATE_TOKEN = "wlu_..."   # не коммитить!
achloc weblate-pull myproject achievement-925950 --lang ru -o po/ru.po
achloc weblate-push myproject achievement-925950 po/ru.po --lang ru --upload-method translate
```
Используются стандартные endpoints `/api/translations/<project>/<component>/<language>/file/` (GET/POST multipart, `Authorization: Token ...`). Метод загрузки по умолчанию `translate` не удаляет существующие переводы; `replace` использовать осторожно. В этом репозитории production Weblate не изменялся — проверка API выполнялась только с мок-сервером в автотестах.

## Ограничения
- Экспорт пропускает legacy-поля (только чтение) и поля с пустым исходным текстом (счётчики в отчёте).
- Поддерживаются `msgctxt/msgid/msgstr`; множественные формы (`msgid_plural/msgstr[]`) не используются и пропускаются с предупреждением.
