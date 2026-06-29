param(
    [switch]$SkipReranker,
    [switch]$SkipLlm,
    [switch]$SkipDockerImages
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

if (-not (Test-Path ".env")) {
    Copy-Item ".env.t4.example" ".env"
}

if (-not (Test-Path ".venv")) {
    Invoke-Checked { python -m venv .venv }
}

Invoke-Checked { .\.venv\Scripts\python.exe -m pip install --upgrade pip }
Invoke-Checked { .\.venv\Scripts\python.exe -m pip install -r requirements.txt }

$downloadArgs = @("--embeddings")
if (-not $SkipReranker) {
    $downloadArgs += "--reranker"
}
if (-not $SkipLlm) {
    $downloadArgs += "--llm"
}
Invoke-Checked { .\.venv\Scripts\python.exe scripts\download_models.py @downloadArgs }

if (-not $SkipDockerImages) {
    Invoke-Checked { docker compose build rag }
    Invoke-Checked { docker pull qdrant/qdrant:v1.12.5 }
    if (-not $SkipLlm) {
        Invoke-Checked { docker pull vllm/vllm-openai:v0.6.6.post1 }
    }

    New-Item -ItemType Directory -Force -Path offline\images | Out-Null
    Invoke-Checked { docker save local-rag:latest -o offline\images\local-rag.tar }
    Invoke-Checked { docker save qdrant/qdrant:v1.12.5 -o offline\images\qdrant.tar }
    if (-not $SkipLlm) {
        Invoke-Checked { docker save vllm/vllm-openai:v0.6.6.post1 -o offline\images\vllm-openai.tar }
    }
}

$manifestPath = "offline\manifest.txt"
New-Item -ItemType Directory -Force -Path offline | Out-Null
$mode = if ($SkipLlm) { "search-only" } else { "full-llm" }
$manifest = @()
$manifest += "Local RAG offline bundle"
$manifest += "Mode: $mode"
$manifest += "Prepared: $((Get-Date).ToString("s"))"
$manifest += ""
$manifest += "Models:"
if (Test-Path models) {
    Get-ChildItem models -Directory | ForEach-Object {
        $sizeGb = [math]::Round((Get-ChildItem $_.FullName -Recurse -File | Measure-Object Length -Sum).Sum / 1GB, 2)
        $manifest += "- $($_.Name): $sizeGb GB"
    }
}
$manifest += ""
$manifest += "Docker images:"
if (Test-Path offline\images) {
    Get-ChildItem offline\images -Filter *.tar | ForEach-Object {
        $sizeGb = [math]::Round($_.Length / 1GB, 2)
        $manifest += "- $($_.Name): $sizeGb GB"
    }
}
$manifest | Set-Content -Path $manifestPath -Encoding UTF8

Write-Host "Offline bundle prepared. Copy this project folder to the target machine."
