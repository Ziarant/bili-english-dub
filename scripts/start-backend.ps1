$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')
$root = Get-ProjectRoot
Ensure-RuntimeDirs -Root $root
$logDir = Join-Path $root 'runtime\logs'
$pidFile = Join-Path $root 'runtime\pids\backend.pid'
$healthUrl = 'http://127.0.0.1:8766/health'

if (Test-HttpOk -Url $healthUrl -TimeoutSec 2) {
    try {
        $existing = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
        if ($existing.name -eq 'bili-en-dub') {
            Write-Output 'backend already running on 127.0.0.1:8766'
            return
        }
    } catch { }
    throw 'Port 8766 is already occupied by another local service. Set BILI_DUB_PORT and update the launchers/extension backend URL, or free the port.'
}

$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Python virtualenv not found: $python" }

Stop-TrackedProcess -PidFile $pidFile -Pattern 'uvicorn.*backend\.server'
$env:BILI_DUB_RUNTIME_DIR = Join-Path $root 'runtime'
$env:HF_HUB_OFFLINE = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUNBUFFERED = '1'
$args = @('-m', 'uvicorn', 'backend.server:app', '--host', '127.0.0.1', '--port', '8766')
$proc = Start-Process -FilePath $python -ArgumentList $args -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir 'backend.out.log') `
    -RedirectStandardError (Join-Path $logDir 'backend.err.log') -PassThru
Set-Content -LiteralPath $pidFile -Value $proc.Id -Encoding ASCII

$ok = $false
for ($i = 0; $i -lt 80; $i++) {
    Start-Sleep -Milliseconds 350
    if (Test-HttpOk -Url $healthUrl -TimeoutSec 2) { $ok = $true; break }
    if ($proc.HasExited) { break }
}
if (-not $ok) {
    $tail = ''
    $errLog = Join-Path $logDir 'backend.err.log'
    if (Test-Path -LiteralPath $errLog) { $tail = (Get-Content -LiteralPath $errLog -Tail 12 -ErrorAction SilentlyContinue | Out-String) }
    throw "backend failed to start. See runtime\logs\backend.err.log`n$tail"
}
Write-Output "backend started: pid=$($proc.Id) url=http://127.0.0.1:8766"
