function Test-KonturRuntimeRoot {
    param([string]$Candidate)
    if ([string]::IsNullOrWhiteSpace($Candidate)) { return $false }
    $resolved = [IO.Path]::GetFullPath($Candidate).TrimEnd('\')
    return (
        (Test-Path -LiteralPath (Join-Path $resolved "app\ocr_app\main.py") -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $resolved "python\pythonw.exe") -PathType Leaf)
    )
}

function Resolve-KonturRuntimeRoot {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ScriptRoot
    )

    $localCandidates = @(
        $ScriptRoot,
        (Join-Path $ScriptRoot "..\..")
    )
    foreach ($candidate in $localCandidates) {
        if (Test-KonturRuntimeRoot $candidate) {
            return [IO.Path]::GetFullPath($candidate).TrimEnd('\')
        }
    }

    if ($env:DOCUMENTUM_RUNTIME_DIR -and (Test-KonturRuntimeRoot $env:DOCUMENTUM_RUNTIME_DIR)) {
        return [IO.Path]::GetFullPath($env:DOCUMENTUM_RUNTIME_DIR).TrimEnd('\')
    }

    $known = @(
        foreach ($candidate in @("C:\ProgramData\KonturNativeOCR", "G:\Documentum\runtime")) {
            if (Test-KonturRuntimeRoot $candidate) {
                [IO.Path]::GetFullPath($candidate).TrimEnd('\')
            }
        }
    )
    if ($known.Count -gt 1) {
        throw "Several Kontur.DOC installations were found. Run the control script from the selected runtime directory."
    }
    if ($known.Count -eq 1) { return $known[0] }
    throw "Kontur.DOC runtime was not found from: $ScriptRoot"
}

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
