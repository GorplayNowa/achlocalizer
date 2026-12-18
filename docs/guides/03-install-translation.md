# 3. Установка готового перевода

**Из каталога:** `achloc catalog-install 925950 --lang russian` или `achloc catalog-sync` (все доступные переводы для установленных игр).

**Из проекта:** в GUI «Установить в Steam…» или `achloc install project.json` / `achloc auto-install project.json`.

Инструмент делает резервную копию, атомарно пишет, перечитывает и проверяет схему; при ошибке восстанавливает оригинал. Перед установкой Steam лучше закрыть — `auto-install` сделает это сам. Для постоянной защиты установите хранитель: `achloc guard --install-autostart`.