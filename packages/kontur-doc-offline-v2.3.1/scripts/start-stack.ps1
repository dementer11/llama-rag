param([switch]$Open)

$ErrorActionPreference = "Stop"
$runtime = if ($env:DOCUMENTUM_RUNTIME_DIR) { $env:DOCUMENTUM_RUNTIME_DIR } else { "G:\Documentum\runtime" }
$data = if ($env:DOCUMENTUM_DATA_DIR) { $env:DOCUMENTUM_DATA_DIR } else { "G:\Documentum\data" }
$env:DOCUMENTUM_RUNTIME_DIR = $runtime
$env:DOCUMENTUM_DATA_DIR = $data
$env:KONTUR_NATIVE_DATA = $data
$mainStart = Join-Path $runtime "start-native.ps1"
if (Test-Path -LiteralPath $mainStart) {
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $mainStart -NoBrowser
} else {
  throw "Documentum runtime не найден: $runtime"
}
& (Join-Path $PSScriptRoot "start-debug.ps1") -Open:$Open
