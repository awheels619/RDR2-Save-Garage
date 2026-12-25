@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip || exit /b 1
".venv\Scripts\python.exe" -m pip install --quiet pycryptodome pytest pyinstaller || exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean ^
    --name GTA5SaveGarage ^
    --add-data "gta5_garage\xbox_cloud\windows;gta5_garage\xbox_cloud\windows" ^
    --collect-submodules Crypto ^
    --exclude-module pytest ^
    --paths . ^
    --onefile ^
    run_gta5_garage.py || exit /b 1
echo built: dist\GTA5SaveGarage.exe
endlocal
