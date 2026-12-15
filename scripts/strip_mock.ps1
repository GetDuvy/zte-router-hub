[CmdletBinding()]
param(
    [switch]$RemoveCode,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$MockDataDir = Join-Path $RepoRoot "data\mock"
$LiveDataDir = Join-Path $RepoRoot "data"
$MockClientPath = Join-Path $RepoRoot "backend\app\zte\mock_client.py"
$MockFixturesDir = Join-Path $RepoRoot "backend\app\zte\fixtures"
$BackendDir = Join-Path $RepoRoot "backend"

function Remove-Target {
    param([string]$TargetPath, [string]$Label)
    if (-not (Test-Path -LiteralPath $TargetPath)) {
        Write-Host "[skip] $Label not present: $TargetPath"
        return
    }
    if ($DryRun) {
        Write-Host "[dry-run] Would remove $Label`: $TargetPath"
        return
    }
    Remove-Item -LiteralPath $TargetPath -Recurse -Force
    Write-Host "[removed] $Label`: $TargetPath"
}

Write-Host "ZTE Router Hub - Mock Cleanup"
Write-Host "Repository: $RepoRoot"
if ($DryRun) {
    Write-Host "Mode: DRY RUN (no files will be deleted)"
}

# 1. Always purge isolated mock runtime data (data/mock/)
Remove-Target -TargetPath $MockDataDir -Label "mock runtime data"

# 2. Optionally remove mock client implementation and XML fixtures
if ($RemoveCode) {
    Remove-Target -TargetPath $MockClientPath -Label "mock client module"
    Remove-Target -TargetPath $MockFixturesDir -Label "mock XML fixtures"
}

# 3. Audit live data/ for any stray synthetic mock MACs
if (Test-Path -LiteralPath $LiveDataDir) {
    $LiveFiles = Get-ChildItem -Path $LiveDataDir -File -Recurse -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notlike "$MockDataDir*" }
    $StrayMatches = @()
    if ($LiveFiles) {
        $StrayMatches = $LiveFiles | Select-String -Pattern "AA:BB:CC:DD:EE:|ExampleNet_|demo-laptop-01" -ErrorAction SilentlyContinue
    }
    if ($StrayMatches.Count -gt 0) {
        Write-Warning "Found $($StrayMatches.Count) synthetic mock marker(s) inside live data/:"
        $StrayMatches | ForEach-Object { Write-Warning "  $($_.Path):$($_.LineNumber)" }
    } else {
        Write-Host "[ok] Live data/ contains zero synthetic mock markers."
    }
} else {
    Write-Host "[ok] Live data/ directory not initialized yet (clean)."
}

# 4. When mock code was actually removed, verify live backend imports cleanly
if ($RemoveCode -and -not $DryRun) {
    Push-Location $BackendDir
    try {
        uv run python -c "import app.main, app.config, app.zte; print('LIVE_IMPORT_OK')"
        if ($LASTEXITCODE -ne 0) {
            throw "Live backend import verification failed with exit code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
}

Write-Host "Done."
