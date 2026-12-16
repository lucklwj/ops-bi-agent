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

function Get-PortOwner([int]$Port) {
  return Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Select-Object -First 1
}

$backendOwner = Get-PortOwner $BackendPort
$frontendOwner = Get-PortOwner $FrontendPort
if ($frontendOwner -and $backendOwner) {
  Write-Host "service already running: http://127.0.0.1:$FrontendPort/workbench" -ForegroundColor Green
  Write-Host "reusing it; stop the existing 3000/8000 processes before restarting." -ForegroundColor DarkGray
  Start-Process "http://127.0.0.1:$FrontendPort/workbench"
  Start-Sleep -Seconds 2
  return
}
if ($frontendOwner) {
  throw "Frontend port $FrontendPort is in use by process $($frontendOwner.OwningProcess); stop it or use -FrontendPort."
}
if ($backendOwner) {
  throw "Backend port $BackendPort is in use by process $($backendOwner.OwningProcess); stop it or use -BackendPort."
}

# Prefer the project virtualenv so the runtime matches requirements.lock.txt.
$python = if (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
Write-Host "python: $python" -ForegroundColor DarkGray

if (-not $SkipData) {
  $needsData = -not (Test-Path "data/prepared/manifest.json")
  if (-not $needsData) {
    try {
      $manifest = Get-Content "data/prepared/manifest.json" -Raw | ConvertFrom-Json
      $views = @($manifest.datasets.online_retail_ii.views)
      if ($views -notcontains "cohort_retention") {
        Write-Host "dataset view cohort_retention missing; rebuilding datasets..." -ForegroundColor Cyan
        $needsData = $true
      }
    } catch {
      Write-Host "dataset manifest unreadable; rebuilding datasets..." -ForegroundColor Yellow
      $needsData = $true
    }
  }
  if ($needsData) {
    Write-Host "preparing datasets (first run or schema update)..." -ForegroundColor Cyan
    if (-not (Test-Path "data/raw")) {
      & $python scripts/fetch_datasets.py
    }
    $prepareArgs = @("scripts/prepare_datasets.py")
    if (Test-Path "data/prepared/manifest.json") {
      $prepareArgs += "--force"
    }
    & $python @prepareArgs
  }
}

$env:BACKEND_URL = "http://127.0.0.1:$BackendPort"
$env:FRONTEND_URL = "http://127.0.0.1:$FrontendPort"
# Local runs must keep the Next.js /api proxy. A production/veFaaS build may
# have been produced with NEXT_DISABLE_REWRITES=1; never reuse that build here.
$env:NEXT_DISABLE_REWRITES = "0"

Push-Location frontend
try {
  if (-not (Test-Path "node_modules")) {
    Write-Host "installing frontend dependencies..." -ForegroundColor Cyan
    & npm install --no-audit --no-fund
  }
  $needsBuild = -not (Test-Path ".next\BUILD_ID")
  if (-not $needsBuild -and -not $SkipBuild) {
    $marker = Get-Item ".next\BUILD_ID"
    $stale = Get-ChildItem -Recurse -File -Include *.ts,*.tsx,*.css,*.json,*.mjs,*.js -ErrorAction SilentlyContinue |
      Where-Object { $_.FullName -notmatch '\\node_modules\\|\\\.next\\' -and $_.LastWriteTimeUtc -gt $marker.LastWriteTimeUtc } |
      Select-Object -First 1
    $needsBuild = $null -ne $stale
  }
  if (-not $needsBuild -and -not $SkipBuild) {
    try {
      $routes = Get-Content ".next\routes-manifest.json" -Raw | ConvertFrom-Json
      $expectedDestination = "$($env:BACKEND_URL)/api/:path*"
      $hasLocalApiRewrite = @($routes.rewrites.afterFiles) | Where-Object {
        $_.source -eq "/api/:path*" -and $_.destination -eq $expectedDestination
      }
      if (-not $hasLocalApiRewrite) {
        Write-Host "frontend build has no local /api rewrite; rebuilding..." -ForegroundColor Cyan
        $needsBuild = $true
      }
    } catch {
      Write-Host "frontend routes manifest unreadable; rebuilding..." -ForegroundColor Yellow
      $needsBuild = $true
    }
  }
  if ($needsBuild) {
    Write-Host "building frontend (BACKEND_URL=$env:BACKEND_URL)..." -ForegroundColor Cyan
    & npm run build
  } else {
    Write-Host "reusing existing frontend build; edit a frontend source file to rebuild." -ForegroundColor DarkGray
  }
  & node "scripts\prepare-standalone.mjs"
} finally {
  Pop-Location
}

Write-Host "starting backend  http://127.0.0.1:$BackendPort" -ForegroundColor Green
$backend = Start-Process -FilePath $python `
  -ArgumentList "-m", "uvicorn", "backend.app:app", "--host", "127.0.0.1", "--port", "$BackendPort" `
  -WorkingDirectory $root -PassThru -WindowStyle Hidden

try {
  Start-Sleep -Seconds 3
  if ($backend.HasExited) {
    throw "Backend failed to start (exit code $($backend.ExitCode)); check uvicorn output or port usage."
  }
  Write-Host "starting frontend http://127.0.0.1:$FrontendPort" -ForegroundColor Green
  Write-Host "open http://127.0.0.1:$FrontendPort/workbench (Ctrl+C stops both)" -ForegroundColor Cyan
  Push-Location frontend
  $env:PORT = "$FrontendPort"
  $env:HOSTNAME = "127.0.0.1"
  & node ".next\standalone\server.js"
} finally {
  Pop-Location -ErrorAction SilentlyContinue
  if ($backend -and -not $backend.HasExited) {
    Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    Write-Host "backend stopped" -ForegroundColor DarkGray
  }
}
