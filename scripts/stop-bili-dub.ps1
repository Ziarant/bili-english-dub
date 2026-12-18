param([switch]$StopBilibili)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')
$root = Get-ProjectRoot
Ensure-RuntimeDirs -Root $root
$pids = Join-Path $root 'runtime\pids'
Stop-TrackedProcess -PidFile (Join-Path $pids 'bridge.pid') -Pattern 'desktop[\\/]bridge\.mjs'
Stop-TrackedProcess -PidFile (Join-Path $pids 'backend.pid') -Pattern 'uvicorn.*backend\.server'
if ($StopBilibili) {
    $biliName = [regex]::Unescape('\u54d4\u54e9\u54d4\u54e9')
    Get-Process -Name $biliName -ErrorAction SilentlyContinue | ForEach-Object {
        try { Stop-Process -Id $_.Id -Force -ErrorAction Stop } catch { }
    }
}
Write-Output 'Bili English Dub background services stopped. The official app.asar was never modified.'
