param(
    [Parameter(Mandatory = $true)]
    [string]$BaseRuntimeTar,

    [Parameter(Mandatory = $true)]
    [string]$ModelsTar,

    [string]$Version = "2.3.2",
    [long]$PartSizeBytes = 1992294400
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BuildRoot = Join-Path $ProjectRoot "build"
$Staging = Join-Path $BuildRoot "runtime-staging"
$ReleaseName = "kontur-doc-offline-v$Version"
$Release = Join-Path (Join-Path $ProjectRoot "dist") $ReleaseName
$RuntimeTar = Join-Path $BuildRoot "native-runtime.tar"

function Assert-File([string]$Path, [string]$Label) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Label not found: $Path"
    }
}

function Reset-Directory([string]$Path, [string]$ExpectedParent) {
    $resolvedParent = [IO.Path]::GetFullPath($ExpectedParent).TrimEnd('\')
    $resolvedPath = [IO.Path]::GetFullPath($Path).TrimEnd('\')
    if (-not $resolvedPath.StartsWith($resolvedParent + '\', [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to reset path outside $resolvedParent`: $resolvedPath"
    }
    if (Test-Path -LiteralPath $resolvedPath) {
        Remove-Item -LiteralPath $resolvedPath -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path $resolvedPath | Out-Null
}

function Split-Archive([string]$Archive, [string]$Destination, [long]$PartSize) {
    $buffer = New-Object byte[] (8MB)
    $input = [IO.File]::OpenRead($Archive)
    try {
        $partNumber = 1
        while ($input.Position -lt $input.Length) {
            $partPath = Join-Path $Destination ((Split-Path -Leaf $Archive) + ".part-{0:D3}" -f $partNumber)
            $output = [IO.File]::Open($partPath, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try {
                $remaining = [Math]::Min($PartSize, $input.Length - $input.Position)
                while ($remaining -gt 0) {
                    $count = [int][Math]::Min($buffer.Length, $remaining)
                    $read = $input.Read($buffer, 0, $count)
                    if ($read -le 0) { throw "Unexpected end of archive: $Archive" }
                    $output.Write($buffer, 0, $read)
                    $remaining -= $read
                }
            } finally {
                $output.Dispose()
            }
            Write-Host "Created $(Split-Path -Leaf $partPath)"
            $partNumber++
        }
    } finally {
        $input.Dispose()
    }
}

function Write-HashFile([string[]]$Files, [string]$Path) {
    $lines = foreach ($file in $Files) {
        $hash = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
        "$hash  $(Split-Path -Leaf $file)"
    }
    [IO.File]::WriteAllLines($Path, $lines, [Text.UTF8Encoding]::new($false))
}

Assert-File $BaseRuntimeTar "Base runtime"
Assert-File $ModelsTar "Model archive"
New-Item -ItemType Directory -Force -Path $BuildRoot, (Join-Path $ProjectRoot "dist") | Out-Null
Reset-Directory $Staging $BuildRoot
Reset-Directory $Release (Join-Path $ProjectRoot "dist")

Write-Host "Extracting base runtime..."
& tar.exe -xf $BaseRuntimeTar -C $Staging
if ($LASTEXITCODE -ne 0) { throw "Could not extract base runtime." }

$App = Join-Path $Staging "app"
foreach ($name in @("native_windows", "ocr_app", "summary_app", "mail_gateway", "debug_web", "web")) {
    $target = Join-Path $App $name
    if (Test-Path -LiteralPath $target) { Remove-Item -LiteralPath $target -Recurse -Force }
    Copy-Item -LiteralPath (Join-Path (Join-Path $ProjectRoot "src") $name) -Destination $App -Recurse -Force
}
Get-ChildItem -LiteralPath $App -Directory -Filter "__pycache__" -Recurse -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force

foreach ($name in @(
    "start-native.ps1", "status-native.ps1", "stop-native.ps1", "configure-mail.ps1", "resolve-runtime-paths.ps1",
    "NATIVE-START.cmd", "NATIVE-STATUS.cmd", "NATIVE-STOP.cmd", "NATIVE-OPEN.cmd", "MAIL-CONFIGURE.cmd",
    "NATIVE-README.txt", "NATIVE-COMPONENTS.txt", "VERSION.txt"
)) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "src\native_windows\$name") -Destination (Join-Path $Staging $name) -Force
}
Copy-Item -LiteralPath (Join-Path $ProjectRoot "src\native_windows\python310._pth") -Destination (Join-Path $Staging "python\python310._pth") -Force

if (Test-Path -LiteralPath $RuntimeTar) { Remove-Item -LiteralPath $RuntimeTar -Force }
Write-Host "Packing integrated runtime..."
& tar.exe -cf $RuntimeTar -C $Staging .
if ($LASTEXITCODE -ne 0) { throw "Could not pack integrated runtime." }

Split-Archive $RuntimeTar $Release $PartSizeBytes
Split-Archive $ModelsTar $Release $PartSizeBytes

$native = Join-Path $ProjectRoot "src\native_windows"
foreach ($name in @(
    "install-native.ps1", "NATIVE-INSTALL-GPU.cmd", "NATIVE-INSTALL-SAFE.cmd",
    "NATIVE-OPEN.cmd", "NATIVE-START.cmd", "NATIVE-STATUS.cmd", "NATIVE-STOP.cmd", "MAIL-CONFIGURE.cmd",
    "NATIVE-README.txt", "NATIVE-COMPONENTS.txt", "configure-mail.ps1",
    "start-native.ps1", "status-native.ps1", "stop-native.ps1", "resolve-runtime-paths.ps1"
)) {
    Copy-Item -LiteralPath (Join-Path $native $name) -Destination $Release -Force
}
Copy-Item -LiteralPath (Join-Path $ProjectRoot "RELEASE-NOTES.md") -Destination $Release -Force

$runtimeParts = @(Get-ChildItem -LiteralPath $Release -Filter "native-runtime.tar.part-*" | Sort-Object Name | ForEach-Object FullName)
$modelParts = @(Get-ChildItem -LiteralPath $Release -Filter "native-models.tar.part-*" | Sort-Object Name | ForEach-Object FullName)
Write-HashFile @($RuntimeTar) (Join-Path $Release "NATIVE-RUNTIME.SHA256")
Write-HashFile $runtimeParts (Join-Path $Release "NATIVE-RUNTIME-PARTS.SHA256")
Write-HashFile @($ModelsTar) (Join-Path $Release "NATIVE-MODELS.SHA256")
Write-HashFile $modelParts (Join-Path $Release "NATIVE-MODELS-PARTS.SHA256")

$manifestFiles = @(Get-ChildItem -LiteralPath $Release -File | Sort-Object Name | ForEach-Object FullName)
Write-HashFile $manifestFiles (Join-Path $Release "MANIFEST.SHA256")
Write-Host "Release ready: $Release" -ForegroundColor Green
