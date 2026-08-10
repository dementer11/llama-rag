function Get-KonturRuntimePaths {
    param(
        [Parameter(Mandatory = $true)]
        [string]$RuntimeRoot
    )

    $resolvedRoot = [IO.Path]::GetFullPath($RuntimeRoot).TrimEnd('\')
    $resolvedData = $null

    if ($env:DOCUMENTUM_DATA_DIR) {
        $resolvedData = [IO.Path]::GetFullPath($env:DOCUMENTUM_DATA_DIR).TrimEnd('\')
    } else {
        $configPath = Join-Path $resolvedRoot "install-paths.json"
        if (Test-Path -LiteralPath $configPath -PathType Leaf) {
            try {
                $config = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
                if ([string]::IsNullOrWhiteSpace([string]$config.data)) {
                    throw "The data path is empty."
                }
                $resolvedData = [IO.Path]::GetFullPath([string]$config.data).TrimEnd('\')
            } catch {
                throw "Invalid Kontur.DOC path configuration: $configPath. $($_.Exception.Message)"
            }
        }
    }

    if (-not $resolvedData) {
        if ($resolvedRoot.Equals("C:\ProgramData\KonturNativeOCR", [StringComparison]::OrdinalIgnoreCase)) {
            $resolvedData = "C:\ProgramData\KonturNativeOCRData"
        } else {
            $resolvedData = [IO.Path]::GetFullPath((Join-Path (Split-Path -Parent $resolvedRoot) "data")).TrimEnd('\')
        }
    }

    [pscustomobject]@{
        Runtime = $resolvedRoot
        Data = $resolvedData
    }
}
