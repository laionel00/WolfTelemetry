@echo off
cd /d "%~dp0"
py -3 "%~dp0wolf_background.py" --stop
if errorlevel 1 python "%~dp0wolf_background.py" --stop
pause
