param(
    [string]$Version = "2.3.2"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BuildRoot = Join-Path $ProjectRoot "build\update-patch"
$Payload = Join-Path $BuildRoot "payload"
$Output = Join-Path $ProjectRoot ("dist\kontur-doc-update-v" + $Version)
$ArchiveName = "kontur-doc-update-v$Version.zip"
$Archive = Join-Path $Output $ArchiveName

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

function Write-HashFile([string[]]$Files, [string]$Path, [string]$RelativeTo) {
    $base = [IO.Path]::GetFullPath($RelativeTo).TrimEnd('\') + '\'
    $lines = foreach ($file in $Files) {
        $resolved = [IO.Path]::GetFullPath($file)
        $relative = $resolved.Substring($base.Length).Replace('\', '/')
        $hash = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash.ToLowerInvariant()
        "$hash  $relative"
    }
    [IO.File]::WriteAllLines($Path, $lines, [Text.UTF8Encoding]::new($false))
}

New-Item -ItemType Directory -Force -Path (Join-Path $ProjectRoot "build"), (Join-Path $ProjectRoot "dist") | Out-Null
Reset-Directory $BuildRoot (Join-Path $ProjectRoot "build")
Reset-Directory $Output (Join-Path $ProjectRoot "dist")
New-Item -ItemType Directory -Force -Path (Join-Path $Payload "app"), (Join-Path $Payload "python") | Out-Null

foreach ($name in @("native_windows", "ocr_app", "summary_app", "mail_gateway", "debug_web", "web")) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "src\$name") -Destination (Join-Path $Payload "app") -Recurse -Force
}
Get-ChildItem -LiteralPath (Join-Path $Payload "app") -Directory -Filter "__pycache__" -Recurse -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force
Get-ChildItem -LiteralPath (Join-Path $Payload "app") -File -Filter "*.pyc" -Recurse -ErrorAction SilentlyContinue |
    Remove-Item -Force

foreach ($name in @(
    "start-native.ps1", "stop-native.ps1", "status-native.ps1", "configure-mail.ps1", "resolve-runtime-paths.ps1",
    "NATIVE-START.cmd", "NATIVE-STOP.cmd", "NATIVE-STATUS.cmd", "NATIVE-OPEN.cmd", "MAIL-CONFIGURE.cmd",
    "NATIVE-README.txt", "NATIVE-COMPONENTS.txt", "VERSION.txt"
)) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "src\native_windows\$name") -Destination (Join-Path $Payload $name) -Force
}
Copy-Item -LiteralPath (Join-Path $ProjectRoot "src\native_windows\python310._pth") -Destination (Join-Path $Payload "python\python310._pth") -Force

$payloadFiles = @(Get-ChildItem -LiteralPath $Payload -Recurse -File | Sort-Object FullName | ForEach-Object FullName)
Write-HashFile $payloadFiles (Join-Path $Payload "PATCH-MANIFEST.SHA256") $Payload

Compress-Archive -Path (Join-Path $Payload "*") -DestinationPath $Archive -CompressionLevel Optimal -Force
$archiveHash = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText(
    (Join-Path $Output "KONTUR-DOC-UPDATE.SHA256"),
    "$archiveHash  $ArchiveName`r`n",
    [Text.UTF8Encoding]::new($false)
)

foreach ($name in @("install-update-patch.ps1", "INSTALL-UPDATE-PATCH.cmd", "INSTALL-UPDATE-PATCH-C.cmd", "UPDATE-PATCH-README.txt")) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination (Join-Path $Output $name) -Force
}
Copy-Item -LiteralPath (Join-Path $ProjectRoot "RELEASE-NOTES.md") -Destination (Join-Path $Output "RELEASE-NOTES.md") -Force

$Bundle = Join-Path $Output "kontur-doc-update-v$Version-bundle.zip"
$bundleFiles = @(Get-ChildItem -LiteralPath $Output -File | Sort-Object Name | ForEach-Object FullName)
Compress-Archive -LiteralPath $bundleFiles -DestinationPath $Bundle -CompressionLevel Optimal -Force

Write-Host "Update patch ready: $Output" -ForegroundColor Green
Get-ChildItem -LiteralPath $Output -File | Select-Object Name, Length
