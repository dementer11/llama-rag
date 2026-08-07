$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$Archive = Join-Path $Kit "kontur-feature-patch-v1.3.0.zip"
$HashFile = Join-Path $Kit "FEATURE-PATCH.SHA256"
$Root = "C:\ProgramData\KonturNativeOCR"
$Target = "C:\ProgramData\KonturNativeOCR\app"
$Data = "C:\ProgramData\KonturNativeOCRData"
$FirewallRule = "Kontur Native OCR LAN 8080"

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
if (-not (Test-Path -LiteralPath (Join-Path $Target "ocr_app\main.py")) -or
    -not (Test-Path -LiteralPath (Join-Path $Root "start-native.ps1"))) {
    Fail "Kontur Native OCR installation was not found."
}
if (-not (Test-Path -LiteralPath $Archive) -or
    -not (Test-Path -LiteralPath $HashFile)) {
    Fail "kontur-feature-patch-v1.3.0.zip or FEATURE-PATCH.SHA256 is missing."
}

$expected = ((Get-Content -LiteralPath $HashFile -Raw).Trim() -split '\s+')[0]
$actual = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected.ToLowerInvariant()) {
    Fail "Feature patch checksum mismatch. Download the files again."
}

$Backup = Join-Path $Data ("patch-backup-v1.3.0-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force -Path $Data | Out-Null
Copy-Item -LiteralPath $Target -Destination $Backup -Recurse -Force

Write-Host "Stopping Kontur Native OCR..."
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "stop-native.ps1")

try {
    Write-Host "Installing feature patch v1.3.0..."
    Expand-Archive -LiteralPath $Archive -DestinationPath $Target -Force

    $existingRule = Get-NetFirewallRule -DisplayName $FirewallRule -ErrorAction SilentlyContinue
    if ($null -eq $existingRule) {
        New-NetFirewallRule `
            -DisplayName $FirewallRule `
            -Direction Inbound `
            -Action Allow `
            -Protocol TCP `
            -LocalPort 8080 `
            -RemoteAddress LocalSubnet `
            -Profile Any | Out-Null
    } else {
        Enable-NetFirewallRule -DisplayName $FirewallRule
    }

    Write-Host "Starting services. Model loading can take several minutes..."
    & powershell.exe -NoProfile -ExecutionPolicy Bypass `
        -File (Join-Path $Root "start-native.ps1") -NoBrowser
    if ($LASTEXITCODE -ne 0) {
        throw "Services did not become ready after the patch."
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
Write-Host "Feature patch v1.3.0 installed." -ForegroundColor Green
Write-Host "OCR DOCX export and standalone document summary are enabled."
Write-Host "LAN access is allowed on TCP 8080 for the local subnet."
Get-NetIPConfiguration | Where-Object { $null -ne $_.IPv4DefaultGateway } | ForEach-Object {
    foreach ($address in $_.IPv4Address.IPAddress) {
        Write-Host ("Open from another computer: http://" + $address + ":8080") -ForegroundColor Cyan
    }
}
Write-Host "Return to the browser and press Ctrl+F5."
Write-Host "Press Enter to close."
[void](Read-Host)
