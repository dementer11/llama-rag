param(
    [switch]$RequireLlm
)

$ErrorActionPreference = "Stop"

$missing = New-Object System.Collections.Generic.List[string]

foreach ($path in @("models\bge-m3", "offline\images\local-rag.tar", "offline\images\qdrant.tar")) {
    if (-not (Test-Path $path)) {
        $missing.Add($path)
    }
}

if ($RequireLlm) {
    foreach ($path in @("models\bge-reranker-v2-m3", "models\qwen2.5-7b-instruct-awq", "offline\images\vllm-openai.tar")) {
        if (-not (Test-Path $path)) {
            $missing.Add($path)
        }
    }
}

if ($missing.Count -gt 0) {
    Write-Host "Missing required bundle files:"
    $missing | ForEach-Object { Write-Host " - $_" }
    exit 1
}

Write-Host "Bundle files are present."

if (Get-Command docker -ErrorAction SilentlyContinue) {
    docker info *> $null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "Docker engine is available."
    } else {
        Write-Host "Docker CLI exists, but Docker engine is not available."
    }
} else {
    Write-Host "Docker CLI is not installed or not in PATH."
}

if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    nvidia-smi --query-gpu=index,name,memory.total --format=csv,noheader
} else {
    Write-Host "nvidia-smi is not available."
}
