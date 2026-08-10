$ErrorActionPreference = "Continue"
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

Write-Host "=== Контур.DOC ==="
if (Test-Path -LiteralPath (Join-Path $Root "profile.txt")) {
    Write-Host "Profile: $((Get-Content -LiteralPath (Join-Path $Root 'profile.txt') -Raw).Trim())"
}

try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 5
    $health | ConvertTo-Json -Depth 8
} catch {
    Write-Warning "Web UI is not ready: $($_.Exception.Message)"
}

$status = Join-Path $Data "native-status.json"
if (Test-Path -LiteralPath $status) {
    Write-Host "=== Runtime status ==="
    Get-Content -LiteralPath $status
}

$smiCommand = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
$smiPath = if ($null -ne $smiCommand) { $smiCommand.Source } else { $null }
if ($null -eq $smiPath) {
    $smiFile = Get-ChildItem "C:\Windows\System32\DriverStore\FileRepository" `
        -Filter nvidia-smi.exe -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($null -ne $smiFile) { $smiPath = $smiFile.FullName }
}
if ($null -ne $smiPath) {
    Write-Host "=== NVIDIA ==="
    & $smiPath --query-gpu=index,name,memory.total,driver_version --format=csv,noheader
}

$supervisorLog = Join-Path $Data "logs\supervisor.log"
if (Test-Path -LiteralPath $supervisorLog) {
    Write-Host "=== Last supervisor log lines ==="
    Get-Content -LiteralPath $supervisorLog -Tail 30
}

Write-Host "Logs: $Data\logs"
