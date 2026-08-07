$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$Archive = Join-Path $Kit "responsive-ui-patch-v1.3.2.zip"
$HashFile = Join-Path $Kit "RESPONSIVE-UI-PATCH.SHA256"
$Target = "C:\ProgramData\KonturNativeOCR\app\web"
$Backup = "C:\ProgramData\KonturNativeOCRData\ui-backup-before-v1.3.2"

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

if ($Target -ne "C:\ProgramData\KonturNativeOCR\app\web") {
    Fail "Internal target path validation failed."
}
if (-not (Test-Path -LiteralPath (Join-Path $Target "index.html"))) {
    Fail "Kontur Native OCR web installation was not found."
}
if (-not (Test-Path -LiteralPath $Archive) -or
    -not (Test-Path -LiteralPath $HashFile)) {
    Fail "Responsive UI patch or checksum file is missing."
}

$expected = ((Get-Content -LiteralPath $HashFile -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected.ToLowerInvariant()) {
    Fail "Responsive UI patch checksum mismatch. Download the files again."
}

New-Item -ItemType Directory -Force -Path $Backup | Out-Null
Copy-Item -LiteralPath (Join-Path $Target "index.html"), `
    (Join-Path $Target "styles.css"), (Join-Path $Target "app.js") `
    -Destination $Backup -Force
Expand-Archive -LiteralPath $Archive -DestinationPath $Target -Force

Write-Host "Responsive UI patch v1.3.2 installed." -ForegroundColor Green
Write-Host "OCR and Summary services were not restarted."
Write-Host "Return to the browser and press Ctrl+F5."
Write-Host "Press Enter to close."
[void](Read-Host)
