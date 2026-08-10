param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[a-f0-9]{32}$")]
    [string]$SourceJobId,

    [Parameter(Mandatory = $true)]
    [ValidatePattern("^[a-f0-9]{32}$")]
    [string]$TargetJobId
)

$ErrorActionPreference = "Stop"
$Data = if ($env:DOCUMENTUM_DATA_DIR) { $env:DOCUMENTUM_DATA_DIR } else { "G:\Documentum\data" }

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", ('"' + $PSCommandPath + '"'),
        "-SourceJobId", $SourceJobId,
        "-TargetJobId", $TargetJobId
    )
    exit 0
}

$source = Join-Path $Data "$SourceJobId\summary"
$target = Join-Path $Data "$TargetJobId\summary"
if (-not (Test-Path -LiteralPath (Join-Path $source "summary.pdf")) -or
    -not (Test-Path -LiteralPath (Join-Path $target "job.json"))) {
    throw "Source result or target summary job was not found."
}

$backup = Join-Path $Data "$TargetJobId\summary-backup-v2.0.0-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
Copy-Item -LiteralPath $target -Destination $backup -Recurse -Force
foreach ($name in @("summary.pdf", "summary.md", "summary.json")) {
    Copy-Item -LiteralPath (Join-Path $source $name) -Destination (Join-Path $target $name) -Force
}
$targetChunks = Join-Path $target "chunks"
if (Test-Path -LiteralPath $targetChunks) {
    Remove-Item -LiteralPath $targetChunks -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $source "chunks") -Destination $target -Recurse -Force
Write-Host "Updated summary result. Backup: $backup" -ForegroundColor Green
