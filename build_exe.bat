@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip pycryptodome pyinstaller || exit /b 1
".venv\Scripts\pyinstaller.exe" --noconfirm --clean --onefile --console ^
    --name RDR2SaveGarage ^
    --add-data "rdr2_garage\xbox_cloud\windows;rdr2_garage\xbox_cloud\windows" ^
    --collect-submodules Crypto ^
    --exclude-module pytest ^
    run_rdr2_garage.py || exit /b 1
echo built: dist\RDR2SaveGarage.exe
endlocal
