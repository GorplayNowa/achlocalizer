# 9. Восстановление оригинальных файлов Steam

**Схема достижений:** `achloc backups --app-id <id>` покажет копии и текущее состояние; `achloc restore --app-id <id>` (или `restore <backup_id>`) вернёт оригинал побайтово. В GUI — кнопка «Восстановить…».

**loginusers.vdf:** автоустановка с `--offline` сохраняет копии в `%LOCALAPPDATA%\AchLocalizer\backups\steam-config\`; восстановить: `achloc guard --restore-loginusers <путь\loginusers-....vdf> --steam "C:\Program Files (x86)\Steam"`.

**Steam после офлайна:** в Steam выберите «Перейти в онлайн» (Steam сбросит WantsOfflineMode).