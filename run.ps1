param(
  [int]$Port = 8000,
  [switch]$SkipData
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

if (-not (Test-Path "frontend/dist/index.html")) {
  Write-Host "frontend not built; run: cd frontend; npm install; npm run build" -ForegroundColor Yellow
}

Write-Host "starting on http://127.0.0.1:$Port" -ForegroundColor Green
& $python -m uvicorn backend.app:app --host 127.0.0.1 --port $Port
