param([switch]$OpenBrowser)
$ErrorActionPreference = 'Stop'
$projectDir = $PSScriptRoot
$runDir = Join-Path $projectDir 'work'
$pythonExe = Join-Path $projectDir 'backend\.venv\Scripts\python.exe'
$viteFile = Join-Path $projectDir 'frontend\node_modules\vite\bin\vite.js'
if (!(Test-Path -LiteralPath $pythonExe) -or !(Test-Path -LiteralPath $viteFile)) { throw 'Install dependencies first. See README.md.' }
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$pidFile = Join-Path $runDir 'dev-processes.json'
if (Test-Path -LiteralPath $pidFile) { throw 'A previous start record exists. Run Stop-Dev.ps1 first, or use the two-terminal commands in README.' }
foreach ($port in @(8000,5173)) {
  $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
  if ($listeners | Where-Object { $_.Port -eq $port }) { throw "Port $port is in use. No existing process was stopped." }
}
$backendProcess = $null
$frontendProcess = $null
try {
  $backendArgs = @('-m','uvicorn','app.main:app','--app-dir',('"'+(Join-Path $projectDir 'backend')+'"'),'--host','127.0.0.1','--port','8000')
  $backendProcess = Start-Process -FilePath $pythonExe -ArgumentList $backendArgs -WorkingDirectory $projectDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runDir 'backend.log') -RedirectStandardError (Join-Path $runDir 'backend-error.log') -PassThru
  $frontendProcess = Start-Process -FilePath (Get-Command node.exe).Source -ArgumentList @(('"'+$viteFile+'"'),'--host','127.0.0.1','--port','5173','--strictPort') -WorkingDirectory (Join-Path $projectDir 'frontend') -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runDir 'frontend.log') -RedirectStandardError (Join-Path $runDir 'frontend-error.log') -PassThru
  @(@{id=$backendProcess.Id; started=$backendProcess.StartTime.ToUniversalTime().ToString('o')},@{id=$frontendProcess.Id; started=$frontendProcess.StartTime.ToUniversalTime().ToString('o')}) | ConvertTo-Json | Set-Content -LiteralPath $pidFile -Encoding UTF8
  $ready = $false
  for ($attempt=0; $attempt -lt 30; $attempt++) {
    Start-Sleep -Milliseconds 500
    $backendProcess.Refresh(); $frontendProcess.Refresh()
    if ($backendProcess.HasExited -or $frontendProcess.HasExited) { throw 'A service exited. See work/*-error.log.' }
    try {
      $health = Invoke-RestMethod 'http://127.0.0.1:8000/api/health' -TimeoutSec 2
      $page = Invoke-WebRequest 'http://127.0.0.1:5173' -UseBasicParsing -TimeoutSec 2
      if ($health.status -eq 'ok' -and $page.StatusCode -eq 200) { $ready=$true; break }
    } catch { }
  }
  if (!$ready) { throw 'Startup timed out. See work logs.' }
  Write-Output 'Frontend: http://127.0.0.1:5173'
  Write-Output 'API: http://127.0.0.1:8000/api/health'
  Write-Output 'Stop: .\Stop-Dev.ps1'
  if ($OpenBrowser) { Start-Process 'http://127.0.0.1:5173' }
} catch {
  foreach ($ownedProcess in @($backendProcess,$frontendProcess)) { if ($null -ne $ownedProcess -and !$ownedProcess.HasExited) { Stop-Process -Id $ownedProcess.Id -ErrorAction SilentlyContinue } }
  if (Test-Path -LiteralPath $pidFile) { Remove-Item -LiteralPath $pidFile }
  throw
}
