$ErrorActionPreference = "SilentlyContinue"
$ScriptRoot = $PSScriptRoot
$pathResolver = Join-Path $ScriptRoot "resolve-runtime-paths.ps1"
if (-not (Test-Path -LiteralPath $pathResolver -PathType Leaf)) { throw "Path resolver is missing: $pathResolver" }
. $pathResolver
$Root = Resolve-KonturRuntimeRoot -ScriptRoot $ScriptRoot
$paths = Get-KonturRuntimePaths -RuntimeRoot $Root
$Root = $paths.Runtime
$Data = $paths.Data
$env:DOCUMENTUM_RUNTIME_DIR = $Root
$env:DOCUMENTUM_DATA_DIR = $Data
$env:KONTUR_NATIVE_DATA = $Data
$PidFile = Join-Path $Data "supervisor.pid"
$StopFile = Join-Path $Data "stop.signal"

New-Item -ItemType Directory -Force -Path $Data | Out-Null
Set-Content -LiteralPath $StopFile -Value "stop" -Encoding ASCII

if (Test-Path -LiteralPath $PidFile) {
    $supervisorPid = (Get-Content -LiteralPath $PidFile -Raw).Trim()
    if ($supervisorPid -match '^\d+$') {
        & taskkill.exe /PID $supervisorPid /T /F 2>$null | Out-Null
    }
    Remove-Item -LiteralPath $PidFile -Force
}

Write-Host "Контур.DOC stopped."
