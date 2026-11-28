$ErrorActionPreference = 'Stop'
# Stop descendants only after verifying the recorded project root process.
function Stop-RecordedProcessTree([int]$parentId, [datetime]$rootStarted) {
  $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$parentId"
  foreach ($child in $children) {
    $childProcess = Get-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
    $childStarted = if ($null -ne $childProcess) { $childProcess.StartTime } else { $null }
    if ($null -ne $childStarted -and $childStarted.ToUniversalTime() -ge $rootStarted) {
      Stop-RecordedProcessTree -parentId $childProcess.Id -rootStarted $rootStarted
    }
  }
  $processToStop = Get-Process -Id $parentId -ErrorAction SilentlyContinue
  $processStarted = if ($null -ne $processToStop) { $processToStop.StartTime } else { $null }
  if ($null -ne $processStarted -and $processStarted.ToUniversalTime() -ge $rootStarted) {
    Stop-Process -InputObject $processToStop -ErrorAction SilentlyContinue
    try { $null = $processToStop.WaitForExit(5000) } catch { }
  }
}
$pidFile = Join-Path $PSScriptRoot 'work\dev-processes.json'
if (!(Test-Path -LiteralPath $pidFile)) { Write-Output 'No recorded project services.'; exit 0 }
$records = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
foreach ($record in $records) {
  $ownedProcess = Get-Process -Id $record.id -ErrorAction SilentlyContinue
  $ownedStarted = if ($null -ne $ownedProcess) { $ownedProcess.StartTime } else { $null }
  if ($null -ne $ownedStarted -and $ownedStarted.ToUniversalTime().ToString('o') -eq $record.started) {
    Stop-RecordedProcessTree -parentId $ownedProcess.Id -rootStarted ($ownedProcess.StartTime.ToUniversalTime())
    Write-Output "Stopped project process $($ownedProcess.Id)."
  }
}
Remove-Item -LiteralPath $pidFile
