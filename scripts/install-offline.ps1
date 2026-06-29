param(
    [switch]$SkipLlm,
    [switch]$UseDevEnv
)

$ErrorActionPreference = "Stop"

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)]
        [scriptblock]$Command
    )

    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE"
    }
}

if ($UseDevEnv) {
    Copy-Item ".env.dev.example" ".env" -Force
} else {
    Copy-Item ".env.t4.example" ".env"
}

if (Test-Path offline\images) {
    Get-ChildItem offline\images -Filter *.tar | ForEach-Object {
        if (-not ($SkipLlm -and $_.Name -like "vllm*")) {
            Invoke-Checked { docker load -i $_.FullName }
        }
    }
}

if ($SkipLlm) {
    Invoke-Checked { docker compose up -d }
} else {
    Invoke-Checked { docker compose --profile llm up -d }
}

Write-Host "Local RAG is starting at http://localhost:8080"
