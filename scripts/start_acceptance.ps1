# AlphaResearch AI — persistent acceptance environment launcher.
# Does not modify the production database; uses data/acceptance/agent_runtime.db
# and the dedicated Edge profile whose localStorage points at the acceptance
# workspace UUIDs.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$db = Join-Path $root 'data\acceptance\agent_runtime.db'
$profile = Join-Path $root 'data\acceptance\edge-profile-9340'
$edge = 'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
if (-not (Test-Path $edge)) { $edge = 'C:\Program Files\Microsoft\Edge\Application\msedge.exe' }
$python = Join-Path $root '.venv\Scripts\python.exe'
$env:ALPHA_RUN_DB = $db

$health = $null
try { $health = (Invoke-WebRequest -Uri 'http://127.0.0.1:8020/api/health' -UseBasicParsing -TimeoutSec 2).StatusCode } catch { }
if ($health -ne 200) {
  Start-Process -FilePath $python -ArgumentList @('-m','uvicorn','app:app','--host','127.0.0.1','--port','8020','--log-level','warning') `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $root 'data\acceptance\server-console.log') `
    -RedirectStandardError (Join-Path $root 'data\acceptance\server-console.err.log')
  for ($i=0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    try { if ((Invoke-WebRequest -Uri 'http://127.0.0.1:8020/api/health' -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) { break } } catch { }
  }
}

New-Item -ItemType Directory -Force $profile | Out-Null
Start-Process -FilePath $edge -ArgumentList @(
  "--user-data-dir=$profile", '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=9340', 'http://127.0.0.1:8020/'
)
Write-Host 'Acceptance server: http://127.0.0.1:8020'
Write-Host "Acceptance DB:      $db"
Write-Host "Edge profile:       $profile"
Write-Host 'Acceptance workspaces:'
Write-Host '  offline/demo/model: ac000000-0000-4000-8000-000000000001'
Write-Host '  uploaded PDF:        ac000000-0000-4000-8000-000000000002'
Write-Host '  online RAG/Wiki:     ac000000-0000-4000-8000-000000000003'
