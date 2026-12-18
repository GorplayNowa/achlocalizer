# 6. Публикация перевода в каталог

**Через GUI:** сохраните проект, затем меню **«Каталог» → «Опубликовать в каталог…»** — укажите папку `catalog/v1` клона `achlocalizer-catalog`, версию, лицензию, авторов и (необязательно) описание. Файл `games/<appid>/<lang>.json` и `index.json` будут созданы автоматически.

**Через CLI:** `achloc catalog-bundle project.json --out catalog/v1 --version 1.0.0 --license CC-BY-4.0 --author "Имя"`.
2. `python tools/validate_catalog.py catalog/v1` и `python tools/build_index.py catalog/v1` в репозитории каталога.
3. PR в ветку **`community`**; после проверки `validate` и ревью мейнтейнер переносит одобренный перевод в **`release`**.
4. Из `release` CI подписывает индекс Ed25519 и публикует GitHub Pages. Подробнее — [https://github.com/GorplayNowa/achlocalizer-catalog](https://github.com/GorplayNowa/achlocalizer-catalog) и [../catalog.md](../catalog.md).