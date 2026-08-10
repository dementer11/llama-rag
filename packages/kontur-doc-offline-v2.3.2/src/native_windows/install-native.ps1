param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("gpu", "safe")]
    [string]$Profile
)

$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$Archive = Join-Path $Kit "native-runtime.tar"
$HashFile = Join-Path $Kit "NATIVE-RUNTIME.SHA256"
$ModelsArchive = Join-Path $Kit "native-models.tar"
$ModelsHashFile = Join-Path $Kit "NATIVE-MODELS.SHA256"
$Target = if ($env:DOCUMENTUM_RUNTIME_DIR) { $env:DOCUMENTUM_RUNTIME_DIR } else { "G:\Documentum\runtime" }
$Data = if ($env:DOCUMENTUM_DATA_DIR) { $env:DOCUMENTUM_DATA_DIR } else { "G:\Documentum\data" }
$TaskName = "Documentum Offline"
$LegacyTaskName = "Kontur Native OCR"
$FirewallRule = "Documentum LAN 8080"
$DiagnosticsFirewallRule = "Kontur.DOC diagnostics LAN 8081"
$MailFirewallRule = "Documentum SMTP LAN 2525"

function Fail([string]$Message) {
    Write-Host ""
    Write-Host "ERROR: $Message" -ForegroundColor Red
    Write-Host "Press Enter to close."
    [void](Read-Host)
    exit 1
}

function Join-RuntimeParts {
    if (Test-Path -LiteralPath $Archive) {
        return $Archive
    }
    $parts = @(Get-ChildItem -LiteralPath $Kit -Filter "native-runtime.tar.part-*" |
        Sort-Object Name)
    if ($parts.Count -eq 0) {
        Fail "native-runtime.tar or its .part-* files are missing."
    }
    $cache = Join-Path $Data "install-cache"
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    $assembled = Join-Path $cache "native-runtime.tar"
    Write-Host "Joining $($parts.Count) runtime parts..."
    $output = [IO.File]::Open(
        $assembled,
        [IO.FileMode]::Create,
        [IO.FileAccess]::Write,
        [IO.FileShare]::None
    )
    try {
        foreach ($part in $parts) {
            Write-Host "  $($part.Name)"
            $input = [IO.File]::OpenRead($part.FullName)
            try { $input.CopyTo($output) } finally { $input.Dispose() }
        }
    } finally {
        $output.Dispose()
    }
    return $assembled
}

function Join-ModelParts {
    if (Test-Path -LiteralPath $ModelsArchive) {
        return $ModelsArchive
    }
    $parts = @(Get-ChildItem -LiteralPath $Kit -Filter "native-models.tar.part-*" |
        Sort-Object Name)
    if ($parts.Count -eq 0) {
        Fail "native-models.tar or its .part-* files are missing."
    }
    $cache = Join-Path $Data "install-cache"
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    $assembled = Join-Path $cache "native-models.tar"
    Write-Host "Joining $($parts.Count) model parts..."
    $output = [IO.File]::Open(
        $assembled,
        [IO.FileMode]::Create,
        [IO.FileAccess]::Write,
        [IO.FileShare]::None
    )
    try {
        foreach ($part in $parts) {
            Write-Host "  $($part.Name)"
            $input = [IO.File]::OpenRead($part.FullName)
            try { $input.CopyTo($output) } finally { $input.Dispose() }
        }
    } finally {
        $output.Dispose()
    }
    return $assembled
}

function Verify-FileHash([string]$Path, [string]$Expected, [string]$Label) {
    Write-Host "Verifying $Label..."
    $actualHash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $Expected.ToLowerInvariant()) {
        Fail "$Label checksum mismatch. Copy the offline package again."
    }
}

function Verify-ExtractedModels {
    $qwenDirectory = Join-Path $Target "models\Qwen3.5-4B-GGUF"
    Verify-FileHash (Join-Path $Target "models\PaddleOCR-VL-1.6\model.safetensors") `
        "85a479d506a11e724e7285d395c551be69f41dbc16b6342d3cacfb189aed71db" `
        "PaddleOCR-VL-1.6 model"
    Verify-FileHash (Join-Path $Target "models\PP-DocLayoutV3_safetensors\model.safetensors") `
        "5ea422c6cc5fe759a47e1357c35639b58173508e025a3131cbe4b6ac59e2b85e" `
        "PP-DocLayoutV3 model"
    Verify-FileHash (Join-Path $qwenDirectory "Qwen_Qwen3.5-4B-Q5_K_M.gguf") `
        "21c4643259ce62ffd979848e5819ce03823fd9e9902279ab54cc0d572d83d33e" `
        "Qwen3.5-4B model"
}

function Extract-ModelsFromPackage {
    if (-not (Test-Path -LiteralPath $ModelsHashFile)) {
        Fail "NATIVE-MODELS.SHA256 is missing next to the installer."
    }
    $archivePath = Join-ModelParts
    $expectedHash = ((Get-Content -LiteralPath $ModelsHashFile -Raw).Trim() -split '\s+')[0]
    Verify-FileHash $archivePath $expectedHash "model archive"
    Write-Host "Extracting models..."
    & tar.exe -xf $archivePath -C $Target
    if ($LASTEXITCODE -ne 0) { Fail "Could not extract the supplemental model package." }
    Verify-ExtractedModels
    if ($archivePath.StartsWith((Join-Path $Data "install-cache"), [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $archivePath -Force
    }
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    $elevatedArguments = @(
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", ('"' + $PSCommandPath + '"'),
        "-Profile", $Profile
    )
    Start-Process -FilePath "powershell.exe" -Verb RunAs `
        -ArgumentList $elevatedArguments
    exit 0
}

if (-not [Environment]::Is64BitOperatingSystem) {
    Fail "64-bit Windows is required."
}
$build = [Environment]::OSVersion.Version.Build
if ($build -lt 19043) {
    Fail "Windows 10 build 19043 (21H1) or newer is required. Current build: $build."
}
if (-not (Test-Path -LiteralPath $HashFile)) {
    Fail "NATIVE-LITE-RUNTIME.SHA256 is missing next to the installer."
}

$Archive = Join-RuntimeParts
Write-Host "Verifying offline archive (this can take several minutes)..."
$expected = ((Get-Content -LiteralPath $HashFile -Raw).Trim() -split '\s+')[0].ToLowerInvariant()
$actual = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($actual -ne $expected) {
    Fail "Archive checksum mismatch. Copy the add-on to the flash drive again."
}

$smiCommand = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
$smiPath = if ($null -ne $smiCommand) { $smiCommand.Source } else { $null }
if ($null -eq $smiPath) {
    $smiFile = Get-ChildItem "C:\Windows\System32\DriverStore\FileRepository" `
        -Filter nvidia-smi.exe -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($null -ne $smiFile) { $smiPath = $smiFile.FullName }
}
if ($Profile -eq "gpu" -and $null -eq $smiPath) {
    Fail "nvidia-smi.exe was not found. Use NATIVE-INSTALL-SAFE.cmd."
}
if ($null -ne $smiPath) {
    Write-Host "Detected GPUs:"
    $gpuRows = @(& $smiPath --query-gpu=index,name,memory.total,driver_version --format=csv,noheader,nounits)
    $gpuRows | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0 -and $Profile -eq "gpu") {
        Fail "NVIDIA driver query failed. Use NATIVE-INSTALL-SAFE.cmd."
    }
    if ($Profile -eq "gpu") {
        if ($gpuRows.Count -lt 2) {
            Fail "GPU profile requires two Tesla T4 vGPUs. Detected: $($gpuRows.Count)."
        }
        foreach ($row in $gpuRows[0..1]) {
            $fields = @($row -split ',' | ForEach-Object { $_.Trim() })
            if ($fields.Count -lt 4 -or $fields[1] -notmatch 'T4' -or [int]$fields[2] -lt 15000) {
                Fail "GPU profile requires two Tesla T4 vGPUs with 16 GB. Found: $row"
            }
        }
        $targetDriver = ($gpuRows[0] -split ',')[-1].Trim()
        if ($targetDriver -ne "461.09") {
            Write-Warning "Release is certified for GRID 461.09; detected $targetDriver."
        }
    }
    $nvidiaDetails = (& $smiPath -q 2>&1 | Out-String)
    if ($nvidiaDetails -match '(?im)License Status\s*:\s*(Unlicensed|Not Licensed)') {
        Write-Warning "NVIDIA GRID license is inactive. The service can be installed, but vGPU performance may be limited."
    }
}

if (-not [IO.Path]::GetFullPath($Target).StartsWith("G:\Documentum\", [StringComparison]::OrdinalIgnoreCase)) {
    Fail "Internal target path validation failed."
}

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $LegacyTaskName -Confirm:$false -ErrorAction SilentlyContinue
if (Test-Path -LiteralPath (Join-Path $Target "stop-native.ps1")) {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Target "stop-native.ps1")
}
if (Test-Path -LiteralPath $Target) {
    Write-Host "Removing the previous native runtime..."
    Remove-Item -LiteralPath $Target -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $Target, $Data | Out-Null

Write-Host "Extracting native runtime..."
& tar.exe -xf $Archive -C $Target
if ($LASTEXITCODE -ne 0) {
    Fail "Could not extract native-runtime.tar."
}
if ($Archive.StartsWith((Join-Path $Data "install-cache"), [StringComparison]::OrdinalIgnoreCase)) {
    Remove-Item -LiteralPath $Archive -Force
}
Extract-ModelsFromPackage
Set-Content -LiteralPath (Join-Path $Target "profile.txt") -Value $Profile -Encoding ASCII
$pathConfig = [ordered]@{ runtime = [IO.Path]::GetFullPath($Target).TrimEnd('\'); data = [IO.Path]::GetFullPath($Data).TrimEnd('\') }
[IO.File]::WriteAllText(
    (Join-Path $Target "install-paths.json"),
    ($pathConfig | ConvertTo-Json),
    [Text.UTF8Encoding]::new($false)
)

$existingRule = Get-NetFirewallRule -DisplayName $FirewallRule -ErrorAction SilentlyContinue
if ($null -eq $existingRule) {
    New-NetFirewallRule -DisplayName $FirewallRule -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 8080 -RemoteAddress LocalSubnet -Profile Any | Out-Null
} else {
    Enable-NetFirewallRule -DisplayName $FirewallRule | Out-Null
}
$existingDiagnosticsRule = Get-NetFirewallRule -DisplayName $DiagnosticsFirewallRule -ErrorAction SilentlyContinue
if ($null -eq $existingDiagnosticsRule) {
    New-NetFirewallRule -DisplayName $DiagnosticsFirewallRule -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 8081 -RemoteAddress LocalSubnet -Profile Any | Out-Null
} else {
    Enable-NetFirewallRule -DisplayName $DiagnosticsFirewallRule | Out-Null
}
$existingMailRule = Get-NetFirewallRule -DisplayName $MailFirewallRule -ErrorAction SilentlyContinue
if ($null -eq $existingMailRule) {
    New-NetFirewallRule -DisplayName $MailFirewallRule -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort 2525 -RemoteAddress LocalSubnet -Profile Any | Out-Null
} else {
    Enable-NetFirewallRule -DisplayName $MailFirewallRule | Out-Null
}

$redist = Join-Path $Target "installers\vc_redist.x64.exe"
if (-not (Test-Path -LiteralPath $redist)) {
    Fail "Microsoft Visual C++ runtime installer is missing."
}
$signature = Get-AuthenticodeSignature -LiteralPath $redist
if ($signature.SignerCertificate.Subject -notmatch "Microsoft") {
    Fail "Visual C++ runtime installer does not have a Microsoft signature."
}
Write-Host "Installing Microsoft Visual C++ runtime..."
$redistProcess = Start-Process -FilePath $redist `
    -ArgumentList "/install", "/quiet", "/norestart" -Wait -PassThru
if ($redistProcess.ExitCode -notin @(0, 1638, 3010)) {
    Fail "Visual C++ runtime installer failed with code $($redistProcess.ExitCode)."
}

Write-Host "Testing profile: $Profile"
& (Join-Path $Target "python\python.exe") `
    (Join-Path $Target "app\native_windows\probe.py") --profile $Profile
if ($LASTEXITCODE -ne 0) {
    if ($Profile -eq "gpu") {
        Fail "CUDA GPU test failed on this GRID driver. Run NATIVE-INSTALL-SAFE.cmd."
    }
    Fail "Native runtime test failed."
}

$startScript = Join-Path $Target "start-native.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$startScript`" -NoBrowser"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $identity.Name `
    -LogonType Interactive -RunLevel Highest
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger `
    -Principal $taskPrincipal -Force | Out-Null

Write-Host "Starting services. First start can take several minutes..."
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $startScript
if ($LASTEXITCODE -ne 0) {
    Fail "Services were installed but did not become ready. Run NATIVE-STATUS.cmd."
}

$health = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/health" -TimeoutSec 10
$ocrGpu = [string]$health.physical_gpu_index
$summaryGpu = [string]$health.summary.physical_gpu_index
if ($Profile -eq "gpu") {
    if ($health.status -ne "ready" -or $health.engine_state -ne "ready" -or
        [string]$health.device -notmatch '^(gpu|cuda)') {
        Fail "OCR did not start on CUDA. State=$($health.engine_state), device=$($health.device)."
    }
    if ($health.summary.model_state -ne "ready" -or
        [string]$health.summary.device -notmatch '^Vulkan') {
        Fail "Qwen did not start on Vulkan. Device=$($health.summary.device)."
    }
    if ($ocrGpu -eq "cpu" -or $summaryGpu -eq "cpu" -or $ocrGpu -eq $summaryGpu) {
        Fail "GPU placement failed: OCR=$ocrGpu, Summary=$summaryGpu. Two different T4 devices are required."
    }
}

Write-Host ""
Write-Host "Installation complete. Web UI: http://127.0.0.1:8080" -ForegroundColor Green
Write-Host "Diagnostics: http://127.0.0.1:8081" -ForegroundColor Green
Write-Host "Profile: $Profile"
Write-Host "OCR physical GPU: $ocrGpu"
Write-Host "Summary physical GPU: $summaryGpu"
Write-Host "Runtime: $Target"
Write-Host "Data and logs: $Data"
Write-Host "Mail setup: $Target\MAIL-CONFIGURE.cmd"
Get-NetIPConfiguration | Where-Object { $null -ne $_.IPv4DefaultGateway } | ForEach-Object {
    foreach ($address in $_.IPv4Address.IPAddress) {
        Write-Host ("Open from another computer: http://" + $address + ":8080") -ForegroundColor Cyan
    }
}
Write-Host "Press Enter to close."
[void](Read-Host)
