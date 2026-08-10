param([switch]$Open)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$healthUrl = "http://127.0.0.1:8081/healthz"

try {
  $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 1
  if ($health.ok) {
    if ($Open) { Start-Process "http://127.0.0.1:8081/" }
    return
  }
} catch {}

$runtimeRoot = if ($env:DOCUMENTUM_RUNTIME_DIR) { $env:DOCUMENTUM_RUNTIME_DIR } else { "G:\Documentum\runtime" }
$dataRoot = if ($env:DOCUMENTUM_DATA_DIR) { $env:DOCUMENTUM_DATA_DIR } else { "G:\Documentum\data" }
$python = Join-Path $runtimeRoot "python\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
  $python = (Get-Command python.exe -ErrorAction Stop).Source
}

$runtime = Join-Path $projectRoot ".runtime"
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$env:PYTHONPATH = Join-Path $projectRoot "src"
$env:OCR_DATA_DIR = $dataRoot
$env:DOCUMENTUM_MAIN_HEALTH = "http://127.0.0.1:8080/api/health"

Start-Process -FilePath $python -ArgumentList @(
  (Join-Path $PSScriptRoot "run-debug.py")
) -WorkingDirectory $projectRoot -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $runtime "debug.out.log") `
  -RedirectStandardError (Join-Path $runtime "debug.err.log")

for ($attempt = 0; $attempt -lt 40; $attempt++) {
  Start-Sleep -Milliseconds 500
  try {
    $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 1
    if ($health.ok) { break }
  } catch {}
}

if (-not $health.ok) { throw "Диагностика не запустилась. Проверьте .runtime\debug.err.log" }
if ($Open) { Start-Process "http://127.0.0.1:8081/" }
