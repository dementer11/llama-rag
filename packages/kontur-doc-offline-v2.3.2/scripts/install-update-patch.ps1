param(
    [string]$Root,
    [string]$Data,
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$HashFile = Join-Path $Kit "KONTUR-DOC-UPDATE.SHA256"
$ManagedApps = @("native_windows", "ocr_app", "summary_app", "mail_gateway", "debug_web", "web")
$ManagedRootFiles = @(
    "start-native.ps1", "stop-native.ps1", "status-native.ps1", "configure-mail.ps1", "resolve-runtime-paths.ps1",
    "NATIVE-START.cmd", "NATIVE-STOP.cmd", "NATIVE-STATUS.cmd", "NATIVE-OPEN.cmd", "MAIL-CONFIGURE.cmd",
    "NATIVE-README.txt", "NATIVE-COMPONENTS.txt", "VERSION.txt"
)

function Fail([string]$Message) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    Write-Host "Press Enter to close."
    [void](Read-Host)
    exit 1
}

function Resolve-InstallRoot([string]$RequestedRoot) {
    if ($RequestedRoot) {
        $resolved = [IO.Path]::GetFullPath($RequestedRoot).TrimEnd('\')
        if (-not (Test-Path -LiteralPath (Join-Path $resolved "app\ocr_app\main.py") -PathType Leaf)) {
            Fail "Kontur.DOC installation was not found at the requested path: $resolved"
        }
        return $resolved
    }
    if ($env:DOCUMENTUM_RUNTIME_DIR) {
        $resolved = [IO.Path]::GetFullPath($env:DOCUMENTUM_RUNTIME_DIR).TrimEnd('\')
        if (Test-Path -LiteralPath (Join-Path $resolved "app\ocr_app\main.py") -PathType Leaf) {
            return $resolved
        }
    }

    $found = @(
        foreach ($candidate in @("C:\ProgramData\KonturNativeOCR", "G:\Documentum\runtime")) {
            if (Test-Path -LiteralPath (Join-Path $candidate "app\ocr_app\main.py") -PathType Leaf) {
                [IO.Path]::GetFullPath($candidate).TrimEnd('\')
            }
        }
    )
    if ($found.Count -gt 1) {
        Fail "Several Kontur.DOC installations were found. Run INSTALL-UPDATE-PATCH-C.cmd for the legacy C: installation, or pass -Root and -Data explicitly."
    }
    if ($found.Count -eq 1) { return $found[0] }
    return $null
}

function Resolve-DataRoot([string]$InstallRoot, [string]$RequestedData) {
    if ($RequestedData) { return [IO.Path]::GetFullPath($RequestedData).TrimEnd('\') }
    if ($env:DOCUMENTUM_DATA_DIR) { return [IO.Path]::GetFullPath($env:DOCUMENTUM_DATA_DIR).TrimEnd('\') }
    $pathConfig = Join-Path $InstallRoot "install-paths.json"
    if (Test-Path -LiteralPath $pathConfig -PathType Leaf) {
        try {
            $config = Get-Content -LiteralPath $pathConfig -Raw | ConvertFrom-Json
            if (-not [string]::IsNullOrWhiteSpace([string]$config.data)) {
                return [IO.Path]::GetFullPath([string]$config.data).TrimEnd('\')
            }
        } catch {
            Fail "Invalid path configuration: $pathConfig. $($_.Exception.Message)"
        }
    }
    if ($InstallRoot.Equals("C:\ProgramData\KonturNativeOCR", [StringComparison]::OrdinalIgnoreCase)) {
        return "C:\ProgramData\KonturNativeOCRData"
    }
    return [IO.Path]::GetFullPath((Join-Path (Split-Path -Parent $InstallRoot) "data")).TrimEnd('\')
}

$Root = Resolve-InstallRoot $Root
if (-not $Root) { Fail "Kontur.DOC installation was not found." }
$Data = Resolve-DataRoot $Root $Data
$PathConfig = Join-Path $Root "install-paths.json"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $arguments = @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $PSCommandPath + '"'),
        "-Root", ('"' + $Root + '"'), "-Data", ('"' + $Data + '"')
    )
    if ($NoStart) { $arguments += "-NoStart" }
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $arguments
    exit 0
}

if (-not (Test-Path -LiteralPath $HashFile -PathType Leaf)) {
    Fail "KONTUR-DOC-UPDATE.SHA256 is missing."
}
$hashLine = (Get-Content -LiteralPath $HashFile -Raw).Trim()
if ($hashLine -notmatch '^([0-9a-fA-F]{64})\s{2}(.+\.zip)$') {
    Fail "Invalid update checksum file."
}
$expectedArchiveHash = $Matches[1].ToLowerInvariant()
$archiveName = $Matches[2]
$Archive = Join-Path $Kit $archiveName
if (-not (Test-Path -LiteralPath $Archive -PathType Leaf)) {
    Fail "Update archive is missing: $archiveName"
}
$actualArchiveHash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actualArchiveHash -ne $expectedArchiveHash) {
    Fail "Update archive checksum mismatch. Download the patch again."
}
if ($archiveName -notmatch '^kontur-doc-update-v(.+)\.zip$') {
    Fail "Unexpected update archive name: $archiveName"
}
$Version = $Matches[1]

New-Item -ItemType Directory -Force -Path $Data | Out-Null
$Staging = Join-Path $Data ("patch-staging-v$Version-" + [Guid]::NewGuid().ToString("N"))
$Backup = Join-Path $Data ("patch-backup-v$Version-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force -Path $Staging, $Backup | Out-Null
$BackupReady = $false
$InstallStarted = $false
$WasRunning = $false
$HadPathConfig = Test-Path -LiteralPath $PathConfig -PathType Leaf

try {
    Expand-Archive -LiteralPath $Archive -DestinationPath $Staging -Force
    $manifestPath = Join-Path $Staging "PATCH-MANIFEST.SHA256"
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        throw "Internal patch manifest is missing."
    }
    foreach ($line in Get-Content -LiteralPath $manifestPath) {
        if ($line -notmatch '^([0-9a-fA-F]{64})\s{2}(.+)$') {
            throw "Invalid line in internal patch manifest."
        }
        $expected = $Matches[1].ToLowerInvariant()
        $relative = $Matches[2].Replace('/', '\')
        $file = [IO.Path]::GetFullPath((Join-Path $Staging $relative))
        $stagingPrefix = [IO.Path]::GetFullPath($Staging).TrimEnd('\') + '\'
        if (-not $file.StartsWith($stagingPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Unsafe path in internal patch manifest: $relative"
        }
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            throw "Patch file is missing: $relative"
        }
        $actual = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) { throw "Patch file checksum mismatch: $relative" }
    }

    $pidFile = Join-Path $Data "supervisor.pid"
    if (Test-Path -LiteralPath $pidFile) {
        $oldPid = (Get-Content -LiteralPath $pidFile -Raw).Trim()
        if ($oldPid -match '^\d+$') {
            $WasRunning = $null -ne (Get-Process -Id ([int]$oldPid) -ErrorAction SilentlyContinue)
        }
    }
    if (-not $WasRunning) {
        $WasRunning = $null -ne (Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction SilentlyContinue)
    }

    Copy-Item -LiteralPath (Join-Path $Root "app") -Destination $Backup -Recurse -Force
    foreach ($name in $ManagedRootFiles) {
        $installed = Join-Path $Root $name
        if (Test-Path -LiteralPath $installed -PathType Leaf) {
            Copy-Item -LiteralPath $installed -Destination $Backup -Force
        }
    }
    if (Test-Path -LiteralPath (Join-Path $Root "python\python310._pth") -PathType Leaf) {
        New-Item -ItemType Directory -Force -Path (Join-Path $Backup "python") | Out-Null
        Copy-Item -LiteralPath (Join-Path $Root "python\python310._pth") -Destination (Join-Path $Backup "python\python310._pth") -Force
    }
    if ($HadPathConfig) {
        Copy-Item -LiteralPath $PathConfig -Destination (Join-Path $Backup "install-paths.json") -Force
    }
    $BackupReady = $true

    $env:DOCUMENTUM_RUNTIME_DIR = $Root
    $env:DOCUMENTUM_DATA_DIR = $Data
    $env:KONTUR_NATIVE_DATA = $Data
    Write-Host "Stopping Kontur.DOC..."
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "stop-native.ps1")
    $InstallStarted = $true

    foreach ($name in $ManagedApps) {
        $destination = Join-Path $Root "app\$name"
        if (Test-Path -LiteralPath $destination) {
            Remove-Item -LiteralPath $destination -Recurse -Force
        }
        Copy-Item -LiteralPath (Join-Path $Staging "app\$name") -Destination (Join-Path $Root "app") -Recurse -Force
    }
    foreach ($name in $ManagedRootFiles) {
        Copy-Item -LiteralPath (Join-Path $Staging $name) -Destination (Join-Path $Root $name) -Force
    }
    Copy-Item -LiteralPath (Join-Path $Staging "python\python310._pth") -Destination (Join-Path $Root "python\python310._pth") -Force
    $pathConfigData = [ordered]@{ runtime = $Root; data = $Data }
    [IO.File]::WriteAllText($PathConfig, ($pathConfigData | ConvertTo-Json), [Text.UTF8Encoding]::new($false))

    foreach ($rule in @(
        @{ Name = "Documentum LAN 8080"; Port = 8080 },
        @{ Name = "Kontur.DOC diagnostics LAN 8081"; Port = 8081 },
        @{ Name = "Documentum SMTP LAN 2525"; Port = 2525 }
    )) {
        $existingRule = Get-NetFirewallRule -DisplayName $rule.Name -ErrorAction SilentlyContinue
        if ($null -eq $existingRule) {
            New-NetFirewallRule -DisplayName $rule.Name -Direction Inbound -Action Allow -Protocol TCP `
                -LocalPort $rule.Port -RemoteAddress LocalSubnet -Profile Any | Out-Null
        } else {
            Enable-NetFirewallRule -DisplayName $rule.Name | Out-Null
        }
    }

    if ($WasRunning -and -not $NoStart) {
        Write-Host "Starting Kontur.DOC. Model loading can take several minutes..."
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "start-native.ps1") -NoBrowser
        if ($LASTEXITCODE -ne 0) { throw "Services did not become ready after the update." }
    }
} catch {
    $failure = $_.Exception.Message
    if ($BackupReady -and $InstallStarted) {
        Write-Host "Update failed; restoring the previous application..." -ForegroundColor Yellow
        $env:DOCUMENTUM_RUNTIME_DIR = $Root
        $env:DOCUMENTUM_DATA_DIR = $Data
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "stop-native.ps1")
        foreach ($name in $ManagedApps) {
            Remove-Item -LiteralPath (Join-Path $Root "app\$name") -Recurse -Force -ErrorAction SilentlyContinue
        }
        Copy-Item -Path (Join-Path $Backup "app\*") -Destination (Join-Path $Root "app") -Recurse -Force
        foreach ($name in $ManagedRootFiles) {
            $saved = Join-Path $Backup $name
            if (Test-Path -LiteralPath $saved -PathType Leaf) {
                Copy-Item -LiteralPath $saved -Destination (Join-Path $Root $name) -Force
            }
        }
        if (Test-Path -LiteralPath (Join-Path $Backup "python\python310._pth") -PathType Leaf) {
            Copy-Item -LiteralPath (Join-Path $Backup "python\python310._pth") -Destination (Join-Path $Root "python\python310._pth") -Force
        }
        if ($HadPathConfig) {
            Copy-Item -LiteralPath (Join-Path $Backup "install-paths.json") -Destination $PathConfig -Force
        } else {
            Remove-Item -LiteralPath $PathConfig -Force -ErrorAction SilentlyContinue
        }
        if ($WasRunning -and -not $NoStart) {
            & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "start-native.ps1") -NoBrowser
        }
        Fail "$failure Previous files were restored from $Backup"
    }
    Fail $failure
} finally {
    if (Test-Path -LiteralPath $Staging) {
        Remove-Item -LiteralPath $Staging -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host ""
Write-Host "Kontur.DOC v$Version update installed." -ForegroundColor Green
Write-Host "Runtime: $Root"
Write-Host "Data: $Data"
Write-Host "Backup: $Backup"
if ($WasRunning -and -not $NoStart) {
    Write-Host "Service was restarted and is ready: http://127.0.0.1:8080" -ForegroundColor Cyan
} else {
    Write-Host "Service remains stopped because it was stopped before the update."
}
Write-Host "Autostart settings were not changed."
Write-Host "Press Enter to close."
[void](Read-Host)
