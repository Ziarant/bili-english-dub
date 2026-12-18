$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')
$root = Get-ProjectRoot
Ensure-RuntimeDirs -Root $root
$logDir = Join-Path $root 'runtime\logs'
$pidFile = Join-Path $root 'runtime\pids\bridge.pid'
$statusFile = Join-Path $root 'runtime\logs\bridge-status.json'
$node = (Get-Command node.exe -ErrorAction SilentlyContinue | Select-Object -First 1).Source
if (-not $node) { $node = (Get-Command node -ErrorAction SilentlyContinue | Select-Object -First 1).Source }
if (-not $node) { throw 'Node.js 22+ was not found on PATH' }

Stop-TrackedProcess -PidFile $pidFile -Pattern 'desktop[\\/]bridge\.mjs'
$env:BILI_DUB_PORT = '8766'
$env:BILI_EN_DUB_DEBUG_PORT = '9229'
$bridgePath = Join-Path $root 'desktop\bridge.mjs'
$bridgeArg = '"' + $bridgePath + '"'
$proc = Start-Process -FilePath $node -ArgumentList $bridgeArg -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $logDir 'bridge.out.log') `
    -RedirectStandardError (Join-Path $logDir 'bridge.err.log') -PassThru
Set-Content -LiteralPath $pidFile -Value $proc.Id -Encoding ASCII
Start-Sleep -Milliseconds 900
if ($proc.HasExited) {
    $tail = ''
    $errLog = Join-Path $logDir 'bridge.err.log'
    if (Test-Path -LiteralPath $errLog) { $tail = (Get-Content -LiteralPath $errLog -Tail 12 -ErrorAction SilentlyContinue | Out-String) }
    throw "desktop bridge failed to start`n$tail"
}
Write-Output "bridge started: pid=$($proc.Id)"
