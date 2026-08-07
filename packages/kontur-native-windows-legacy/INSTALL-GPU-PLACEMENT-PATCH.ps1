$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$Archive = Join-Path $Kit "kontur-gpu-placement-patch-v1.3.1.zip"
$HashFile = Join-Path $Kit "GPU-PLACEMENT-PATCH.SHA256"
$Root = "C:\ProgramData\KonturNativeOCR"
$Target = "C:\ProgramData\KonturNativeOCR\app"
$Data = "C:\ProgramData\KonturNativeOCRData"

function Fail([string]$Message) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    Write-Host "Press Enter to close."
    [void](Read-Host)
    exit 1
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $arguments = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", ('"' + $PSCommandPath + '"')
    )
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $arguments
    exit 0
}

if ($Target -ne "C:\ProgramData\KonturNativeOCR\app") {
    Fail "Internal target path validation failed."
}
if (-not (Test-Path -LiteralPath (Join-Path $Target "native_windows\supervisor.py")) -or
    -not (Test-Path -LiteralPath (Join-Path $Root "start-native.ps1"))) {
    Fail "Kontur Native OCR installation was not found."
}
if (-not (Test-Path -LiteralPath $Archive) -or
    -not (Test-Path -LiteralPath $HashFile)) {
    Fail "GPU placement patch or checksum file is missing."
}

$expected = ((Get-Content -LiteralPath $HashFile -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected.ToLowerInvariant()) {
    Fail "GPU placement patch checksum mismatch. Download the files again."
}

$Backup = Join-Path $Data ("gpu-placement-backup-v1.3.1-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force -Path $Data | Out-Null
Copy-Item -LiteralPath $Target -Destination $Backup -Recurse -Force

Write-Host "Stopping services..."
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "stop-native.ps1")

try {
    Expand-Archive -LiteralPath $Archive -DestinationPath $Target -Force
    Write-Host "Starting services. GPU detection and model loading can take several minutes..."
    & powershell.exe -NoProfile -ExecutionPolicy Bypass `
        -File (Join-Path $Root "start-native.ps1") -NoBrowser
    if ($LASTEXITCODE -ne 0) {
        throw "Services did not become ready after the patch."
    }
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 10
    $ocrGpu = [string]$health.physical_gpu_index
    $summaryGpu = [string]$health.summary.physical_gpu_index
    if ($summaryGpu -ne "cpu" -and $ocrGpu -eq $summaryGpu) {
        throw "GPU placement verification failed: OCR and Summary report GPU $ocrGpu."
    }
} catch {
    Write-Host "Patch failed; restoring the previous application..." -ForegroundColor Yellow
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "stop-native.ps1")
    Copy-Item -Path (Join-Path $Backup "*") -Destination $Target -Recurse -Force
    & powershell.exe -NoProfile -ExecutionPolicy Bypass `
        -File (Join-Path $Root "start-native.ps1") -NoBrowser
    Fail $_.Exception.Message
}

Write-Host ""
Write-Host "GPU placement patch v1.3.1 installed." -ForegroundColor Green
Write-Host "OCR physical GPU: $ocrGpu"
Write-Host "Summary physical GPU: $summaryGpu"
Write-Host "Run parallel OCR and Summary, then verify with nvidia-smi.exe -l 1."
Write-Host "Return to the browser and press Ctrl+F5."
Write-Host "Press Enter to close."
[void](Read-Host)
