param(
    [switch]$KeepBilibili,
    [switch]$SkipBilibili
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')
$root = Get-ProjectRoot
Ensure-RuntimeDirs -Root $root
$logDir = Join-Path $root 'runtime\logs'
$launcherLog = Join-Path $logDir 'launcher.log'
function Write-LaunchLog([string]$Text) {
    $line = "[{0}] {1}" -f (Get-Date -Format 'HH:mm:ss'), $Text
    Add-Content -LiteralPath $launcherLog -Value $line -Encoding UTF8
    Write-Output $line
}

try {
    # DSH and some Electron-based shells export ELECTRON_RUN_AS_NODE=1.
    # Inheriting that variable would turn the official client into plain Node.
    Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
    & (Join-Path $PSScriptRoot 'start-backend.ps1')
    & (Join-Path $PSScriptRoot 'start-bridge.ps1')
    if ($SkipBilibili) {
        Write-LaunchLog 'backend and bridge ready (Bilibili launch skipped)'
        return
    }

    # The client is called 哔哩哔哩. Keep this script pure ASCII so Windows
    # PowerShell 5.1 can parse it even without a UTF-8 BOM.
    $biliName = [regex]::Unescape('\u54d4\u54e9\u54d4\u54e9')
    $exeCandidates = @(
        "E:\Program Files\$biliName\bilibili\$biliName.exe",
        "C:\Program Files\$biliName\bilibili\$biliName.exe",
        "D:\Program Files\$biliName\bilibili\$biliName.exe"
    )
    $exe = $exeCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    $running = @(Get-Process -Name $biliName -ErrorAction SilentlyContinue)
    $mainWindow = $running | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
    if (-not $exe -and $mainWindow -and $mainWindow.Path) { $exe = $mainWindow.Path }
    if (-not $exe) { throw 'Bilibili desktop client (bilibili.exe) was not found.' }

    $debugPort = 9229
    $cdpUrl = "http://127.0.0.1:$debugPort/json/version"
    $cdpAlreadyOpen = Test-HttpOk -Url $cdpUrl -TimeoutSec 2

    if ($cdpAlreadyOpen -and $mainWindow) {
        Write-LaunchLog 'Bilibili is already running with the desktop bridge port'
    } else {
        if ($running.Count -gt 0) {
            if ($KeepBilibili) { throw 'Bilibili is running without the debug port. Close it first or rerun without -KeepBilibili.' }
            Write-LaunchLog 'Restarting Bilibili with local injection port (login data is kept)'
            if ($mainWindow) { try { [void]$mainWindow.CloseMainWindow() } catch { } }
            $deadline = (Get-Date).AddSeconds(4)
            while ((Get-Date) -lt $deadline -and @(Get-Process -Name $biliName -ErrorAction SilentlyContinue).Count -gt 0) {
                Start-Sleep -Milliseconds 300
            }
            Get-Process -Name $biliName -ErrorAction SilentlyContinue | ForEach-Object {
                try { Stop-Process -Id $_.Id -Force -ErrorAction Stop } catch { }
            }
            Start-Sleep -Milliseconds 800
        }
        $args = @("--remote-debugging-port=$debugPort", '--remote-allow-origins=*', '--no-sandbox')
        $biliOut = Join-Path $logDir 'bili.out.log'
        $biliErr = Join-Path $logDir 'bili.err.log'
        Start-Process -FilePath $exe -ArgumentList $args -WorkingDirectory (Split-Path -Parent $exe) `
            -WindowStyle Normal -RedirectStandardOutput $biliOut -RedirectStandardError $biliErr | Out-Null
        $started = $false
        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-HttpOk -Url $cdpUrl -TimeoutSec 1) { $started = $true; break }
        }
        if (-not $started) { throw 'Bilibili was started, but its local CDP port 9229 did not open.' }
        Write-LaunchLog 'Bilibili launched with the local injection port'
    }
    $health = 'http://127.0.0.1:8766/health'
    $bridgeOk = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 500
        if (Test-Path -LiteralPath (Join-Path $logDir 'bridge-status.json')) {
            try {
                $st = Get-Content -LiteralPath (Join-Path $logDir 'bridge-status.json') -Raw | ConvertFrom-Json
                if ($st.cdpConnected -and $st.attached.Count -gt 0) { $bridgeOk = $true; break }
            } catch { }
        }
    }
    if ($bridgeOk) {
        Write-LaunchLog 'English dubbing UI injected. Click the EN pill or right-click the video.'
    } else {
        Write-LaunchLog 'Services are running; bridge is waiting for a Bilibili page target. Check runtime\logs\bridge.out.log.'
    }
} catch {
    Write-LaunchLog ("ERROR: " + $_.Exception.Message)
    throw
}
