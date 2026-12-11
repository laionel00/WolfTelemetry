$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$vbsPath = Join-Path ([Environment]::GetFolderPath('Startup')) 'Wolf Telemetry.vbs'
if (Test-Path -LiteralPath $vbsPath) { Remove-Item -LiteralPath $vbsPath -Force }
$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { & $py.Source -3 (Join-Path $root 'wolf_background.py') --stop }
else {
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) { & $python.Source (Join-Path $root 'wolf_background.py') --stop }
    else { New-Item -ItemType File -Path (Join-Path $root 'data\.wolf_background.stop') -Force | Out-Null }
}
Write-Host 'Inicializacao automatica removida e parada solicitada.' -ForegroundColor Green
