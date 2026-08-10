$ErrorActionPreference = "Stop"
$connections = Get-NetTCPConnection -LocalPort 8081 -State Listen -ErrorAction SilentlyContinue
$debugProcessIds = @($connections | Select-Object -ExpandProperty OwningProcess -Unique)
foreach ($debugProcessId in $debugProcessIds) {
  $process = Get-CimInstance Win32_Process -Filter "ProcessId = $debugProcessId"
  if ($process.CommandLine -match 'run-debug\.py') {
    Stop-Process -Id $debugProcessId -Force
  }
}
