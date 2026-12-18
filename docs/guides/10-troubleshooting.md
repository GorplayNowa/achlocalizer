# 10. Диагностика проблем

- **Перевод не виден в Steam:** Steam мог перезаписать `appcache\stats`. Проверьте `achloc backups --app-id <id>` (`current_file_state`), установите хранитель `achloc guard --install-autostart` или запустите `auto-install --offline`. Убедитесь, что язык клиента Steam — русский.
- **После обновления игры перевод пропал/устарел:** хранитель не восстанавливает старую схему, а создаёт `%LOCALAPPDATA%\AchLocalizer\installed\<appid>\stale-report.json` и `proposed.bin`. Проверьте отчёт и примените перенос: `achloc guard --apply-transfer <appid>`.
- **Хранитель не включил офлайн:** в `loginusers.vdf` несколько аккаунтов без однозначного `MostRecent=1`; укажите `--account <SteamID|AccountName>`.
- **Каталог не загружается:** проверьте `https://gorplaynowa.github.io/achlocalizer-catalog/v1/index.json` и `.sig`; официальный каталог обязан иметь валидную подпись.
- **Ошибка прав записи:** закройте Steam и запустите инструмент с правами, достаточными для папки Steam, либо скопируйте схему вручную (оригинал не трогайте).
- **SmartScreen/антивирус:** сборки не подписаны; сверьте SHA-256 из релиза; ложное срабатывание PyInstaller возможно. Подробнее — [../limitations.md](../limitations.md), [../guard.md](../guard.md).