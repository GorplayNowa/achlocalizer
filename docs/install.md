# Установка AchLocalizer

## Windows без Python (рекомендуется)
1. Откройте [GitHub Releases](https://github.com/GorplayNowa/achlocalizer/releases).
2. Скачайте нужный архив:
   - GUI: `achlocalizer-<версия>-windows-gui-x64.zip`;
   - CLI: `achlocalizer-<версия>-windows-cli-x64.zip`;
   - хранитель: `achlocalizer-<версия>-windows-guard-x64.zip`.
3. Распакуйте архив в любую папку (например, `C:\Tools\AchLocalizer`) и запустите `AchLocalizer.exe`.
4. Проверьте скачанные файлы по `SHA256SUMS.txt` из релиза (PowerShell):
   ```powershell
   Get-FileHash .\achlocalizer-*-windows-gui-x64.zip -Algorithm SHA256
   ```

> Сборки пока **не подписаны**. SmartScreen/антивирус может предупредить о неизвестном издателе или дать ложное срабатывание (типично для PyInstaller). Скачивайте только из официального релиза и сверяйте SHA-256; не отключайте антивирус без необходимости. Если файл заблокирован антивирусом, добавьте папку в исключения только после проверки хеша.

## Установка из исходников (Python 3.10+)
```powershell
git clone https://github.com/GorplayNowa/achlocalizer
cd achlocalizer
pip install -e ".[dev]"
python -m pytest
achloc --version
```
Требуется Python 3.10 или 3.12 (проверено), PySide6 для GUI, PyYAML для YAML. Для сборки exe нужен PyInstaller (`scripts\build_exe.ps1`).

## Хранитель
Для постоянной защиты переводов запустите:
```powershell
achloc guard --install-autostart
```
или в GUI: «Настройки» → «Хранитель переводов». По умолчанию Steam остаётся онлайн, хранитель восстанавливает переводы после перезаписи; опция `--force-offline` включает автономный режим.
