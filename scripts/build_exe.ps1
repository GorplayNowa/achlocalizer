# Builds self-contained Windows executables with PyInstaller:
#   dist\achloc\achloc.exe                               (console CLI)
#   dist\AchLocalizer\AchLocalizer.exe  (GUI, no console)
# Usage: powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1 [-SkipGui] [-SkipCli]
param(
    [switch]$SkipGui,
    [switch]$SkipCli,
    [switch]$SkipGuard
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (python -c "import PyInstaller" 2>$null)) {
    Write-Host "Установка PyInstaller..."
    pip install --disable-pip-version-check pyinstaller
}

if (-not $SkipCli) {
    Write-Host "Сборка CLI: dist\achloc\achloc.exe"
    python -m PyInstaller --noconfirm --clean --onedir --console `
        --name "achloc" `
        --paths src --hidden-import yaml `
        --exclude-module PySide6 --exclude-module shiboken6 --exclude-module PIL --exclude-module tkinter `
        --distpath dist --workpath build\pyinstaller-cli --specpath build `
        scripts\cli_entry.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller CLI build failed" }
}

if (-not $SkipGuard) {
    Write-Host "Сборка хранителя: dist\AchLocalizer-Guard\AchLocalizer-Guard.exe"
    python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name "AchLocalizer-Guard" `
        --paths src `
        --exclude-module PySide6 --exclude-module shiboken6 --exclude-module PIL --exclude-module tkinter --exclude-module pytest `
        --distpath dist --workpath build\pyinstaller-guard --specpath build `
        scripts\guard_entry.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller guard build failed" }
}

if (-not $SkipGui) {
    Write-Host "Сборка GUI: dist\AchLocalizer\AchLocalizer.exe"
    python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name "AchLocalizer" `
        --icon "$root\src\achlocalizer\assets\icon.ico" `
        --add-data "$root\src\achlocalizer\assets;achlocalizer\assets" `
        --paths src --hidden-import yaml `
        --exclude-module tkinter --exclude-module pytest --exclude-module PIL `
        --exclude-module PySide6.QtWebEngineCore --exclude-module PySide6.QtWebEngineWidgets --exclude-module PySide6.QtWebEngineQuick `
        --exclude-module PySide6.Qt3DCore --exclude-module PySide6.Qt3DRender --exclude-module PySide6.Qt3DAnimation --exclude-module PySide6.Qt3DExtras --exclude-module PySide6.Qt3DInput --exclude-module PySide6.Qt3DLogic `
        --exclude-module PySide6.QtMultimedia --exclude-module PySide6.QtMultimediaWidgets `
        --exclude-module PySide6.QtQuick --exclude-module PySide6.QtQuick3D --exclude-module PySide6.QtQuickWidgets --exclude-module PySide6.QtQuickControls2 --exclude-module PySide6.QtQml `
        --exclude-module PySide6.QtPdf --exclude-module PySide6.QtPdfWidgets --exclude-module PySide6.QtSql --exclude-module PySide6.QtTest `
        --exclude-module PySide6.QtOpenGL --exclude-module PySide6.QtOpenGLWidgets --exclude-module PySide6.QtCharts --exclude-module PySide6.QtDataVisualization --exclude-module PySide6.QtGraphs `
        --exclude-module PySide6.QtBluetooth --exclude-module PySide6.QtNfc --exclude-module PySide6.QtPositioning --exclude-module PySide6.QtSerialPort --exclude-module PySide6.QtWebChannel --exclude-module PySide6.QtWebSockets --exclude-module PySide6.QtSensors --exclude-module PySide6.QtHelp --exclude-module PySide6.QtDesigner --exclude-module PySide6.QtUiTools --exclude-module PySide6.QtDBus --exclude-module PySide6.QtXml `
        --distpath dist --workpath build\pyinstaller-gui --specpath build `
        scripts\gui_entry.py
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller GUI build failed" }
}

Write-Host "Готово:"
if (-not $SkipCli) { Write-Host "  dist\achloc\achloc.exe" }
if (-not $SkipGuard) { Write-Host "  dist\AchLocalizer-Guard\AchLocalizer-Guard.exe" }
if (-not $SkipGui) { Write-Host "  dist\AchLocalizer\AchLocalizer.exe" }
