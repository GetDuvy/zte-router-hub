param(
    [switch]$Mock,
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$FrontendDist = Join-Path $RepoRoot "frontend\dist\index.html"

if (-not (Test-Path $FrontendDist)) {
    Write-Warning "Built frontend not found at $FrontendDist. API and /mcp will still start, but '/' SPA UI requires 'npm run build' inside frontend/."
}

if ($Mock) {
    $env:ZTE_MOCK = "true"
    Write-Host "Starting ZTE Router Hub in MOCK mode on http://127.0.0.1:$Port" -ForegroundColor Cyan
} else {
    Write-Host "Starting ZTE Router Hub on http://127.0.0.1:$Port" -ForegroundColor Cyan
}

Push-Location $BackendDir
try {
    uv run uvicorn app.main:app --host 127.0.0.1 --port $Port
} finally {
    Pop-Location
}
