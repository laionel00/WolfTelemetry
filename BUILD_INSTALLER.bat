@echo off
setlocal
cd /d "%~dp0"
set "WOLF_VERSION="
for /f "tokens=3" %%V in ('findstr /B /C:"#define WolfVersion " WolfTelemetry.iss') do set "WOLF_VERSION=%%~V"
if not defined WOLF_VERSION exit /b 1
set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
    echo Instale o Inno Setup 6 com o idioma portugues brasileiro.
    exit /b 1
)
call BUILD_WINDOWS.bat <nul
if errorlevel 1 exit /b 1
if not exist "dist\WolfTelemetry.exe" exit /b 1
powershell -NoProfile -Command "Compress-Archive -LiteralPath 'dist\WolfTelemetry.exe' -DestinationPath 'dist\WolfTelemetry-Portable-%WOLF_VERSION%.zip' -Force"
if errorlevel 1 exit /b 1
"%ISCC%" "WolfTelemetry.iss"
exit /b %errorlevel%
