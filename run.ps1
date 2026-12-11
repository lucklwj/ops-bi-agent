[CmdletBinding()]
param(
  [int]$BackendPort = 8000,
  [int]$FrontendPort = 3000,
  [switch]$SkipData,
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Prefer the project virtualenv so the runtime matches requirements.lock.txt.
$python = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
Write-Host "python: $python" -ForegroundColor DarkGray

if (-not $SkipData -and -not (Test-Path "data/prepared/manifest.json")) {
  Write-Host "preparing datasets (first run)..." -ForegroundColor Cyan
  & $python scripts/fetch_datasets.py
  & $python scripts/prepare_datasets.py
}

$env:BACKEND_URL = "http://127.0.0.1:$BackendPort"
$env:FRONTEND_URL = "http://127.0.0.1:$FrontendPort"

Push-Location frontend
try {
  if (-not (Test-Path "node_modules")) {
    Write-Host "installing frontend dependencies..." -ForegroundColor Cyan
    & npm install --no-audit --no-fund
  }
  if (-not $SkipBuild -or -not (Test-Path ".next\BUILD_ID")) {
    Write-Host "building frontend (BACKEND_URL=$env:BACKEND_URL)..." -ForegroundColor Cyan
    & npm run build
  }
} finally {
  Pop-Location
}

Write-Host "starting backend  http://127.0.0.1:$BackendPort" -ForegroundColor Green
$backend = Start-Process -FilePath $python `
  -ArgumentList "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", "$BackendPort" `
  -WorkingDirectory $root -PassThru -WindowStyle Hidden

try {
  Start-Sleep -Seconds 3
  Write-Host "starting frontend http://127.0.0.1:$FrontendPort" -ForegroundColor Green
  Write-Host "open http://127.0.0.1:$FrontendPort/workbench (Ctrl+C stops both)" -ForegroundColor Cyan
  Push-Location frontend
  & node "node_modules\next\dist\bin\next" start -p $FrontendPort
} finally {
  Pop-Location -ErrorAction SilentlyContinue
  if ($backend -and -not $backend.HasExited) {
    Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    Write-Host "backend stopped" -ForegroundColor DarkGray
  }
}
