$ErrorActionPreference = "SilentlyContinue"
$Data = "C:\ProgramData\KonturNativeOCRData"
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

Write-Host "Kontur Native OCR stopped."
