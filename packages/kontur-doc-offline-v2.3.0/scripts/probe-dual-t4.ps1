$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$nvidiaSmi = (Get-Command nvidia-smi.exe -ErrorAction Stop).Source
$rows = & $nvidiaSmi `
  --query-gpu=index,name,driver_version,memory.total,memory.free,utilization.gpu,temperature.gpu,power.limit `
  --format=csv,noheader,nounits

if ($LASTEXITCODE -ne 0) {
  throw "nvidia-smi завершился с кодом $LASTEXITCODE"
}

$gpus = @($rows | ForEach-Object {
  $fields = @($_ -split ',' | ForEach-Object { $_.Trim() })
  [pscustomobject]@{
    index = [int]$fields[0]
    name = $fields[1]
    driver = $fields[2]
    memory_total_mb = [int]$fields[3]
    memory_free_mb = [int]$fields[4]
    utilization_pct = [int]$fields[5]
    temperature_c = [int]$fields[6]
    power_limit_w = [double]$fields[7]
  }
})

$runtimeRoot = if ($env:DOCUMENTUM_RUNTIME_DIR) { $env:DOCUMENTUM_RUNTIME_DIR } else { "G:\Documentum\runtime" }
$python = Join-Path $runtimeRoot "python\python.exe"
$torch = $null
if (Test-Path -LiteralPath $python) {
  try {
    $torch = (& $python -c "import json,torch; print(json.dumps({'version':torch.__version__,'cuda':torch.version.cuda,'available':torch.cuda.is_available(),'count':torch.cuda.device_count(),'devices':[{'index':i,'name':torch.cuda.get_device_name(i),'capability':list(torch.cuda.get_device_capability(i))} for i in range(torch.cuda.device_count())]}))" | ConvertFrom-Json)
  } catch {
    $torch = [pscustomobject]@{ error = $_.Exception.Message }
  }
}

$isDualT4 = $gpus.Count -eq 2 -and @($gpus | Where-Object { $_.name -notmatch 'T4' }).Count -eq 0
$enoughMemory = $gpus.Count -eq 2 -and @($gpus | Where-Object { $_.memory_total_mb -lt 15000 }).Count -eq 0
$cudaReady = $null -ne $torch -and $torch.available -and $torch.count -eq 2
$sm75 = $cudaReady -and @($torch.devices | Where-Object { $_.capability[0] -ne 7 -or $_.capability[1] -ne 5 }).Count -eq 0

[pscustomobject]@{
  checked_at = (Get-Date).ToString('o')
  project = $projectRoot
  ready_for_dual_t4_profile = [bool]($isDualT4 -and $enoughMemory -and $cudaReady -and $sm75)
  checks = [pscustomobject]@{
    exactly_two_t4 = $isDualT4
    at_least_15000_mb_each = $enoughMemory
    torch_sees_two_cuda_devices = $cudaReady
    compute_capability_sm75 = $sm75
  }
  gpus = $gpus
  torch = $torch
  recommendation = if ($isDualT4 -and $enoughMemory -and $cudaReady -and $sm75) {
    'GPU 0: PaddleOCR-VL FP16; GPU 1: llama.cpp CUDA + Qwen3-14B Q5_K_M; reserve 1024-1536 MB on each GPU.'
  } else {
    'Профиль dual-t4 не включать: одна или несколько аппаратных проверок не прошли.'
  }
} | ConvertTo-Json -Depth 8
