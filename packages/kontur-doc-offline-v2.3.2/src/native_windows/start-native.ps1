param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"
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
$Python = Join-Path $Root "python\pythonw.exe"
$Supervisor = Join-Path $Root "app\native_windows\supervisor.py"

New-Item -ItemType Directory -Force -Path $Data | Out-Null
Remove-Item -LiteralPath $StopFile -Force -ErrorAction SilentlyContinue

$running = $false
if (Test-Path -LiteralPath $PidFile) {
    $oldPid = (Get-Content -LiteralPath $PidFile -Raw).Trim()
    if ($oldPid -match '^\d+$') {
        $running = $null -ne (Get-Process -Id ([int]$oldPid) -ErrorAction SilentlyContinue)
    }
}

if (-not $running) {
    $process = Start-Process -FilePath $Python `
        -ArgumentList @('"' + $Supervisor + '"') `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -PassThru
    Set-Content -LiteralPath $PidFile -Value $process.Id -Encoding ASCII
    Write-Host "Контур.DOC started (PID $($process.Id))."
} else {
    Write-Host "Контур.DOC is already running (PID $oldPid)."
}

$deadline = (Get-Date).AddMinutes(20)
do {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 3
        if ($health.status -in @("ok", "ready")) {
            Write-Host "Web UI is ready: http://127.0.0.1:8080"
            if (-not $NoBrowser) {
                Start-Process "http://127.0.0.1:8080"
            }
            exit 0
        }
    } catch {
        Start-Sleep -Seconds 2
    }
} while ((Get-Date) -lt $deadline)

Write-Error "Web UI was not ready after 20 minutes. Run NATIVE-STATUS.cmd."
exit 1
