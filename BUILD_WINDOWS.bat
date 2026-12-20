@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 goto failed
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r requirements-desktop.txt
if errorlevel 1 goto failed
".venv\Scripts\python.exe" generate_icon.py
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --windowed --name WolfTelemetry --icon "assets\wolf_telemetry.ico" --add-data "dashboard.html;." --add-data "dynamics.html;." --add-data "overlays.html;." --add-data "preferences.js;." --add-data "coach.html;." --hidden-import _duckdb --hidden-import wolf --collect-all webview desktop_app.py
if errorlevel 1 goto failed

echo.
echo Executavel criado em dist\WolfTelemetry.exe
echo Copie o executavel para uma pasta com permissao de escrita; o banco fica em data\wolf_telemetry.db ao lado dele.
pause
exit /b 0

:failed
echo.
echo Falha no build. Confira a mensagem acima.
pause
exit /b 1