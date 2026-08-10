$ErrorActionPreference = "Stop"

$runtime = "G:\Documentum\runtime"
$data = "G:\Documentum\data"
$stack = "G:\srv-ocr-pdf\scripts\start-stack.ps1"
$oldRuntime = "C:\ProgramData\KonturNativeOCR"
$oldData = "C:\ProgramData\KonturNativeOCRData"
$resultFile = "G:\Documentum\migration-complete.txt"
$errorFile = "G:\Documentum\migration-error.txt"

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $PSCommandPath + '"')
    )
    exit 0
}

try {
    foreach ($required in @(
        "$runtime\python\python.exe",
        "$runtime\app\ocr_app\main.py",
        "$runtime\models\PaddleOCR-VL-1.6\model.safetensors",
        "$runtime\models\Qwen3.5-4B-GGUF\Qwen_Qwen3.5-4B-Q5_K_M.gguf",
        "$data\logs\supervisor.log",
        $stack
    )) {
        if (-not (Test-Path -LiteralPath $required)) {
            throw "Cannot clean C drive: required file is missing: $required"
        }
    }

    $listener = Get-NetTCPConnection -LocalPort 8080 -State Listen -ErrorAction Stop |
        Select-Object -First 1
    $webProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($listener.OwningProcess)"
    if ([IO.Path]::GetFullPath($webProcess.ExecutablePath) -ne "G:\Documentum\runtime\python\python.exe") {
        throw "Cannot clean C drive: port 8080 is not running from G:\Documentum\runtime"
    }

    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument (
        '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $stack + '"'
    )
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $taskPrincipal = New-ScheduledTaskPrincipal -UserId $identity.Name `
        -LogonType Interactive -RunLevel Highest
    Unregister-ScheduledTask -TaskName "Kontur Native OCR" -Confirm:$false -ErrorAction SilentlyContinue
    Register-ScheduledTask -TaskName "Documentum Offline" -Action $action -Trigger $trigger `
        -Principal $taskPrincipal -Force | Out-Null

    foreach ($oldPath in @($oldRuntime, $oldData)) {
        if (-not (Test-Path -LiteralPath $oldPath)) { continue }
        $resolved = (Resolve-Path -LiteralPath $oldPath).Path
        if ($resolved -notin @($oldRuntime, $oldData)) {
            throw "Refusing to delete an unexpected path: $resolved"
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }

    "Migration completed at $((Get-Date).ToString('o'))" |
        Set-Content -LiteralPath $resultFile -Encoding ASCII
    if (Test-Path -LiteralPath $errorFile) {
        Remove-Item -LiteralPath $errorFile -Force
    }
} catch {
    ($_ | Out-String) | Set-Content -LiteralPath $errorFile -Encoding ASCII
    throw
}
