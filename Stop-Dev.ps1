$ErrorActionPreference = 'Stop'
$pidFile = Join-Path $PSScriptRoot 'work\dev-processes.json'
if (!(Test-Path -LiteralPath $pidFile)) { Write-Output 'No recorded project services.'; exit 0 }
$records = Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json
foreach ($record in $records) {
  $ownedProcess = Get-Process -Id $record.id -ErrorAction SilentlyContinue
  if ($null -ne $ownedProcess -and $ownedProcess.StartTime.ToUniversalTime().ToString('o') -eq $record.started) {
    Stop-Process -Id $ownedProcess.Id
    Write-Output "Stopped project process $($ownedProcess.Id)."
  }
}
Remove-Item -LiteralPath $pidFile
