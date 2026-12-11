@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0DESINSTALAR_INICIALIZACAO_AUTOMATICA.ps1"
if errorlevel 1 (echo Falha ao desativar inicializacao automatica. & pause) else (pause)
