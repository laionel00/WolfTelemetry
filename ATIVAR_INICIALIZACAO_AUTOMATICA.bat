@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0INSTALAR_INICIALIZACAO_AUTOMATICA.ps1"
if errorlevel 1 (echo Falha ao configurar inicializacao automatica. & pause) else (pause)
