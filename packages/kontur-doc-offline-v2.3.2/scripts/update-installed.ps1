param(
    [string]$Target,
    [string]$Data
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

function Fail([string]$Message) { Write-Host "ERROR: $Message" -ForegroundColor Red; exit 1 }

if ([string]::IsNullOrWhiteSpace($Target)) {
    $installed = @(
        foreach ($candidate in @("C:\ProgramData\KonturNativeOCR", "G:\Documentum\runtime")) {
            if (Test-Path -LiteralPath (Join-Path $candidate "app\ocr_app\main.py") -PathType Leaf) { $candidate }
        }
    )
    if ($installed.Count -ne 1) {
        Fail "Specify -Target explicitly: no installation or more than one installation was found."
    }
    $Target = $installed[0]
}
if ([string]::IsNullOrWhiteSpace($Data)) {
    $Data = if ([IO.Path]::GetFullPath($Target).TrimEnd('\').Equals("C:\ProgramData\KonturNativeOCR", [StringComparison]::OrdinalIgnoreCase)) {
        "C:\ProgramData\KonturNativeOCRData"
    } else {
        Join-Path (Split-Path -Parent $Target) "data"
    }
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $PSCommandPath + '"'),
        "-Target", ('"' + $Target + '"'),
        "-Data", ('"' + $Data + '"')
    )
    exit 0
}
if (-not (Test-Path -LiteralPath (Join-Path $Target "app\ocr_app\main.py"))) {
    Fail "Installed runtime was not found at $Target"
}

$versionLine = (Get-Content -LiteralPath (Join-Path $ProjectRoot "src\native_windows\VERSION.txt") -First 1)
$version = if ($versionLine -match '(\d+\.\d+\.\d+)') { $Matches[1] } else { "current" }
$backup = Join-Path $Data ("source-backup-$version-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force -Path $backup | Out-Null
foreach ($name in @("ocr_app", "summary_app", "native_windows", "web", "mail_gateway", "debug_web")) {
    $installed = Join-Path $Target "app\$name"
    if (Test-Path -LiteralPath $installed) {
        Copy-Item -LiteralPath $installed -Destination $backup -Recurse -Force
    }
}

Write-Host "Stopping services..."
$env:DOCUMENTUM_DATA_DIR = $Data
$env:KONTUR_NATIVE_DATA = $Data
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Target "stop-native.ps1")

foreach ($name in @("ocr_app", "summary_app", "native_windows", "web", "mail_gateway", "debug_web")) {
    $source = Join-Path $ProjectRoot "src\$name"
    $destination = Join-Path $Target "app\$name"
    New-Item -ItemType Directory -Force -Path $destination | Out-Null
    Copy-Item -Path (Join-Path $source "*") -Destination $destination -Recurse -Force
}
foreach ($name in @(
    "start-native.ps1", "stop-native.ps1", "status-native.ps1", "configure-mail.ps1", "resolve-runtime-paths.ps1",
    "NATIVE-START.cmd", "NATIVE-STOP.cmd", "NATIVE-STATUS.cmd", "NATIVE-OPEN.cmd", "MAIL-CONFIGURE.cmd",
    "NATIVE-README.txt", "NATIVE-COMPONENTS.txt", "VERSION.txt"
)) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "src\native_windows\$name") -Destination (Join-Path $Target $name) -Force
}
$pathConfig = [ordered]@{ runtime = [IO.Path]::GetFullPath($Target).TrimEnd('\'); data = [IO.Path]::GetFullPath($Data).TrimEnd('\') }
[IO.File]::WriteAllText((Join-Path $Target "install-paths.json"), ($pathConfig | ConvertTo-Json), [Text.UTF8Encoding]::new($false))

$mailRule = Get-NetFirewallRule -DisplayName "Documentum SMTP LAN 2525" -ErrorAction SilentlyContinue
if ($null -eq $mailRule) {
    New-NetFirewallRule -DisplayName "Documentum SMTP LAN 2525" -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 2525 -RemoteAddress LocalSubnet -Profile Any | Out-Null
}

Write-Host "Starting Контур.DOC $version..."
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Target "start-native.ps1") -NoBrowser
if ($LASTEXITCODE -ne 0) { Fail "Services did not become ready. Backup: $backup" }

Write-Host "Контур.DOC $version is ready. Backup: $backup" -ForegroundColor Green
Write-Host "Mail setup: $Target\MAIL-CONFIGURE.cmd" -ForegroundColor Cyan
