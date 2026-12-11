# Instala a inicializacao para o usuario atual, sem administrador.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcher = Join-Path $root 'wolf_background.py'
if (-not (Test-Path -LiteralPath $launcher)) { throw 'wolf_background.py nao encontrado.' }

$python = $null
$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) {
    $python = (& $py.Source -3 -c 'import sys; print(sys.executable)' 2>$null | Select-Object -First 1)
}
if (-not $python) {
    $p = Get-Command python -ErrorAction SilentlyContinue
    if ($p) { $python = (& $p.Source -c 'import sys; print(sys.executable)' 2>$null | Select-Object -First 1) }
}
if (-not $python -or -not (Test-Path -LiteralPath $python)) { throw 'Python 3 nao encontrado. Instale Python 3.10+ e execute novamente.' }
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw ('pythonw.exe nao encontrado junto ao Python: ' + $python) }

$startup = [Environment]::GetFolderPath('Startup')
if (-not $startup) { throw 'Pasta Inicializar do Windows nao localizada.' }
$vbsPath = Join-Path $startup 'Wolf Telemetry.vbs'
# Script de inicializacao oculto. Cuidado com aspas em pastas com espacos.
$escape = { param([string]$s) $s.Replace('"','""') }
$command = '"' + $pythonw + '" "' + $launcher + '"'
$vbs = "Set sh = CreateObject(""WScript.Shell"")`r`nsh.Run ""$(& $escape $command)"", 0, False`r`n"
[System.IO.File]::WriteAllText($vbsPath, $vbs, [System.Text.UTF8Encoding]::new($false))

# Ja inicia agora, sem aguardar novo login.
Start-Process -FilePath $pythonw -ArgumentList ('"' + $launcher + '"') -WorkingDirectory $root -WindowStyle Hidden
Write-Host 'Wolf Telemetry configurado para iniciar automaticamente quando voce entrar no Windows.' -ForegroundColor Green
Write-Host 'Acesse o painel: http://127.0.0.1:8765'
Write-Host ('Inicializacao instalada em: ' + $vbsPath)
Write-Host 'Para desativar, use DESINSTALAR_INICIALIZACAO_AUTOMATICA.bat'
