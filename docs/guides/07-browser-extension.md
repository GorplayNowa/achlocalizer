# 7. Установка браузерного расширения

Скачайте архив `achlocalizer-extension-chrome-<версия>.zip` или `...-firefox-...zip` из [релизов интеграций](https://github.com/GorplayNowa/achlocalizer-integrations/releases), распакуйте.
- Chrome/Edge/Vivaldi: `chrome://extensions` (или `vivaldi://extensions`) → «Режим разработчика» → «Загрузить распакованное расширение». Для версии 0.1.1 и новее.
- Firefox 128+: `about:debugging` → «Загрузить временное дополнение» → `manifest.json`.
- После установки или обновления распакованного расширения нажмите «Обновить» в списке расширений и перезагрузите открытую вкладку достижений (F5). В popup должно появиться «В кэше: N перевод(ов)…».
Расширение работает на `steamcommunity.com/achievements/<appid>`, `steamcommunity.com/id/<name>/achievements/<appid>`, `steamcommunity.com/profiles/<id>/achievements/<appid>` и страницах статистики, проверяет подпись каталога и не меняет файлы Steam. Кнопка расширения открывает настройки языка/каталога.