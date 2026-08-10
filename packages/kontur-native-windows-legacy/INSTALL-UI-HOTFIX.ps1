$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$Archive = Join-Path $Kit "web-ui-hotfix-v1.2.1.zip"
$HashFile = Join-Path $Kit "UI-HOTFIX.SHA256"
$Target = "C:\ProgramData\KonturNativeOCR\app\web"
$Backup = "C:\ProgramData\KonturNativeOCRData\ui-backup-before-v1.2.1"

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
    Fail "Native OCR installation was not found at $Target."
}
if (-not (Test-Path -LiteralPath $Archive) -or
    -not (Test-Path -LiteralPath $HashFile)) {
    Fail "web-ui-hotfix-v1.2.1.zip or UI-HOTFIX.SHA256 is missing."
}

$expected = ((Get-Content -LiteralPath $HashFile -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected.ToLowerInvariant()) {
    Fail "UI hotfix checksum mismatch. Download the files again."
}

New-Item -ItemType Directory -Force -Path $Backup | Out-Null
Copy-Item -LiteralPath (Join-Path $Target "index.html"), `
    (Join-Path $Target "styles.css"), (Join-Path $Target "app.js") `
    -Destination $Backup -Force
Expand-Archive -LiteralPath $Archive -DestinationPath $Target -Force

Write-Host "UI hotfix v1.2.1 installed." -ForegroundColor Green
Write-Host "OCR services were not restarted; the active job was not interrupted."
Write-Host "Return to the browser and press Ctrl+F5."
Write-Host "Press Enter to close."
[void](Read-Host)
