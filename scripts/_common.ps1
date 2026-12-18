$ErrorActionPreference = 'Stop'

function Get-ProjectRoot {
    return (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}

function Ensure-RuntimeDirs {
    param([string]$Root)
    foreach ($rel in @('runtime', 'runtime\logs', 'runtime\pids', 'runtime\jobs')) {
        $dir = Join-Path $Root $rel
        if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    }
}

function Test-HttpOk {
    param([string]$Url, [int]$TimeoutSec = 2)
    try {
        $r = Invoke-WebRequest -Uri $Url -TimeoutSec $TimeoutSec -UseBasicParsing -ErrorAction Stop
        return ($r.StatusCode -ge 200 -and $r.StatusCode -lt 300)
    } catch {
        return $false
    }
}

function Test-TrackedProcess {
    param([string]$PidFile, [string]$Pattern)
    if (-not (Test-Path -LiteralPath $PidFile)) { return $null }
    try {
        $storedId = [int](Get-Content -LiteralPath $PidFile -Raw).Trim()
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$storedId" -ErrorAction SilentlyContinue
        if ($proc -and $proc.CommandLine -and $proc.CommandLine -match $Pattern) { return $proc }
    } catch { }
    return $null
}

function Stop-TrackedProcess {
    param([string]$PidFile, [string]$Pattern)
    $proc = Test-TrackedProcess -PidFile $PidFile -Pattern $Pattern
    if ($proc) {
        try { Stop-Process -Id $proc.ProcessId -Force -ErrorAction Stop } catch { }
        Start-Sleep -Milliseconds 400
    }
    if (Test-Path -LiteralPath $PidFile) { Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue }
}
