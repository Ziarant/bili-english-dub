$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')
$root = Get-ProjectRoot
$label = [regex]::Unescape('\u542f\u52a8\u54d4\u54e9\u54d4\u54e9\u82f1\u8bed\u914d\u97f3')
$biliName = [regex]::Unescape('\u54d4\u54e9\u54d4\u54e9')
$shortcutPath = Join-Path $root ($label + '.lnk')
$ws = New-Object -ComObject WScript.Shell
$s = $ws.CreateShortcut($shortcutPath)
$s.TargetPath = (Get-Command powershell.exe).Source
$s.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $root 'scripts\start-bili-dub.ps1') + '"'
$s.WorkingDirectory = $root
$s.Description = 'Start Bilibili with local English dubbing'
$candidates = @(
    "E:\Program Files\$biliName\bilibili\$biliName.exe",
    "C:\Program Files\$biliName\bilibili\$biliName.exe",
    "D:\Program Files\$biliName\bilibili\$biliName.exe"
)
$exe = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if ($exe) { $s.IconLocation = "$exe,0" }
$s.Save()
Write-Output "shortcut created: $shortcutPath"
