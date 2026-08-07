param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("gpu", "safe")]
    [string]$Profile
)

$ErrorActionPreference = "Stop"
$Kit = $PSScriptRoot
$Archive = Join-Path $Kit "native-runtime-lite.tar"
$HashFile = Join-Path $Kit "NATIVE-LITE-RUNTIME.SHA256"
$ModelsArchive = Join-Path $Kit "native-models.tar"
$ModelsHashFile = Join-Path $Kit "NATIVE-MODELS.SHA256"
$Target = "C:\ProgramData\KonturNativeOCR"
$Data = "C:\ProgramData\KonturNativeOCRData"
$TaskName = "Kontur Native OCR"
$PaddleImage = Join-Path $Kit "images\paddleocr-vl-web-1.1.0.tar"
$QwenImage = Join-Path $Kit "images\pdf-summary-llm-qwen35-2.1.0.tar"

$PaddleImageHash = "7b4b21b2ff4efc014d6c6b4940ca021793ec7f3e5b29013047cabdad8e85ad7c"
$QwenImageHash = "88cb6095092d838937fc36a3adee04756610d92153bd10068801144d363d8478"
$PaddleModelLayer = "0d63ef0be5cf7cb7fedef65a3c94b33c820388d7147cdb32c01fff3141ae516b"
$PaddleLayoutLayer = "3475c16aec5c964bb416d764a272380ff386fe5028f328cfb741366881aa5bfa"
$QwenModelLayer = "1ec02f68bdcc6203baaa8f6eed8893132acb098f23df4211b6c9edd3c159a330"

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
    $parts = @(Get-ChildItem -LiteralPath $Kit -Filter "native-runtime-lite.tar.part-*" |
        Sort-Object Name)
    if ($parts.Count -eq 0) {
        Fail "native-runtime-lite.tar or its .part-* files are missing."
    }
    $cache = Join-Path $Data "install-cache"
    New-Item -ItemType Directory -Force -Path $cache | Out-Null
    $assembled = Join-Path $cache "native-runtime-lite.tar"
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
        Fail "Old model images are missing and native-models.tar.part-* files were not found."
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
        Fail "$Label checksum mismatch. This patch requires the original v2.1.0 offline kit."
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
        Fail "NATIVE-MODELS.SHA256 is missing. Download the supplemental model files from the Release."
    }
    $archivePath = Join-ModelParts
    $expectedHash = ((Get-Content -LiteralPath $ModelsHashFile -Raw).Trim() -split '\s+')[0]
    Verify-FileHash $archivePath $expectedHash "supplemental model archive"
    Write-Host "Extracting models from the supplemental package..."
    & tar.exe -xf $archivePath -C $Target
    if ($LASTEXITCODE -ne 0) { Fail "Could not extract the supplemental model package." }
    Verify-ExtractedModels
    if ($archivePath.StartsWith((Join-Path $Data "install-cache"), [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $archivePath -Force
    }
}

function Extract-ModelsFromOldKit {
    if (-not (Test-Path -LiteralPath $PaddleImage) -or
        -not (Test-Path -LiteralPath $QwenImage)) {
        Write-Warning "Original Docker model images are incomplete; using supplemental model package."
        Extract-ModelsFromPackage
        return
    }
    Verify-FileHash $PaddleImage $PaddleImageHash "old PaddleOCR image"
    Verify-FileHash $QwenImage $QwenImageHash "old Qwen image"

    $extractRoot = Join-Path $Data "native-model-extract"
    if ($extractRoot -ne "C:\ProgramData\KonturNativeOCRData\native-model-extract") {
        Fail "Internal model extraction path validation failed."
    }
    Remove-Item -LiteralPath $extractRoot -Recurse -Force -ErrorAction SilentlyContinue
    $paddleBlobs = Join-Path $extractRoot "paddle"
    $qwenBlobs = Join-Path $extractRoot "qwen"
    New-Item -ItemType Directory -Force -Path $paddleBlobs, $qwenBlobs | Out-Null

    Write-Host "Extracting OCR models from the old Docker image..."
    & tar.exe -xf $PaddleImage -C $paddleBlobs `
        "blobs/sha256/$PaddleModelLayer" "blobs/sha256/$PaddleLayoutLayer"
    if ($LASTEXITCODE -ne 0) { Fail "Could not read OCR model layers." }
    & tar.exe -xf (Join-Path $paddleBlobs "blobs\sha256\$PaddleModelLayer") `
        -C $Target "models/PaddleOCR-VL-1.6"
    if ($LASTEXITCODE -ne 0) { Fail "Could not extract PaddleOCR-VL-1.6." }
    & tar.exe -xf (Join-Path $paddleBlobs "blobs\sha256\$PaddleLayoutLayer") `
        -C $Target "models/PP-DocLayoutV3_safetensors"
    if ($LASTEXITCODE -ne 0) { Fail "Could not extract PP-DocLayoutV3." }

    Write-Host "Extracting Qwen model from the old Docker image..."
    & tar.exe -xf $QwenImage -C $qwenBlobs "blobs/sha256/$QwenModelLayer"
    if ($LASTEXITCODE -ne 0) { Fail "Could not read the Qwen model layer." }
    & tar.exe -xf (Join-Path $qwenBlobs "blobs\sha256\$QwenModelLayer") `
        -C $Target "models/Qwen_Qwen3.5-4B-Q5_K_M.gguf"
    if ($LASTEXITCODE -ne 0) { Fail "Could not extract Qwen3.5-4B." }
    $qwenDirectory = Join-Path $Target "models\Qwen3.5-4B-GGUF"
    New-Item -ItemType Directory -Force -Path $qwenDirectory | Out-Null
    Move-Item -LiteralPath (Join-Path $Target "models\Qwen_Qwen3.5-4B-Q5_K_M.gguf") `
        -Destination (Join-Path $qwenDirectory "Qwen_Qwen3.5-4B-Q5_K_M.gguf") -Force

    Verify-ExtractedModels
    Remove-Item -LiteralPath $extractRoot -Recurse -Force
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
    & $smiPath --query-gpu=index,name,memory.total,driver_version --format=csv,noheader
    if ($LASTEXITCODE -ne 0 -and $Profile -eq "gpu") {
        Fail "NVIDIA driver query failed. Use NATIVE-INSTALL-SAFE.cmd."
    }
    $nvidiaDetails = (& $smiPath -q 2>&1 | Out-String)
    if ($nvidiaDetails -match '(?im)License Status\s*:\s*(Unlicensed|Not Licensed)') {
        Write-Warning "NVIDIA GRID license is inactive. The service can be installed, but vGPU performance may be limited."
    }
}

if ($Target -ne "C:\ProgramData\KonturNativeOCR") {
    Fail "Internal target path validation failed."
}

Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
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
Extract-ModelsFromOldKit
Set-Content -LiteralPath (Join-Path $Target "profile.txt") -Value $Profile -Encoding ASCII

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

Write-Host ""
Write-Host "Installation complete. Web UI: http://127.0.0.1:8080" -ForegroundColor Green
Write-Host "Profile: $Profile"
Write-Host "Runtime: $Target"
Write-Host "Data and logs: $Data"
Write-Host "Press Enter to close."
[void](Read-Host)
