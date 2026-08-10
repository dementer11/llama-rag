param(
    [string]$Recipient = "",
    [string]$RelayHost = "",
    [int]$RelayPort = 25,
    [int]$ListenPort = 2525,
    [switch]$StartTls,
    [string]$RelayUsername = "",
    [string]$RelayPassword = ""
)

$ErrorActionPreference = "Stop"
$ScriptRoot = Split-Path -Parent $PSCommandPath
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
$SettingsPath = Join-Path $Data "mail\mail-settings.json"

if ([string]::IsNullOrWhiteSpace($Recipient)) {
    $value = Read-Host "Service email address [documents@documentum.local]"
    $Recipient = if ([string]::IsNullOrWhiteSpace($value)) { "documents@documentum.local" } else { $value }
}
if ([string]::IsNullOrWhiteSpace($RelayHost)) {
    $RelayHost = Read-Host "Internal SMTP relay (empty = keep replies in outbox)"
}

$settings = [ordered]@{
    enabled = $true
    listen_host = "0.0.0.0"
    listen_port = $ListenPort
    recipient = $Recipient
    sender = "documentum@documentum.local"
    relay_host = $RelayHost
    relay_port = $RelayPort
    relay_starttls = [bool]$StartTls
    relay_username = $RelayUsername
    relay_password = $RelayPassword
    max_message_mb = 200
    poll_seconds = 2
    job_timeout_minutes = 180
}
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $SettingsPath) | Out-Null
[IO.File]::WriteAllText($SettingsPath, ($settings | ConvertTo-Json), [Text.UTF8Encoding]::new($false))

Write-Host "Mail settings saved: $SettingsPath" -ForegroundColor Green
if ([string]::IsNullOrWhiteSpace($RelayHost)) {
    Write-Warning "Relay is empty: incoming mail is accepted and replies are kept in $Data\mail\outbox"
}
if (Test-Path -LiteralPath (Join-Path $Root "stop-native.ps1")) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "stop-native.ps1")
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "start-native.ps1") -NoBrowser
}
Write-Host "Mail address: $Recipient | incoming SMTP port: $ListenPort" -ForegroundColor Cyan
