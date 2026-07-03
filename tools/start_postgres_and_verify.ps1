param(
    [string]$PgBin = "C:\Program Files\PostgreSQL\17\bin",
    [string]$DataDir = "C:\Puneet\Eaton\Project\Persues_H03\cps-dim-rtos-panelboard\deployiq-agent-dashboard\.pgdata",
    [string]$HealthUrl = "http://127.0.0.1:8090/api/health"
)

$pgCtl = Join-Path $PgBin "pg_ctl.exe"
$pgReady = Join-Path $PgBin "pg_isready.exe"
$logFile = Join-Path $DataDir "server.log"

if (-not (Test-Path $pgCtl)) {
    Write-Error "pg_ctl.exe not found at $pgCtl"
    exit 1
}

if (-not (Test-Path $DataDir)) {
    Write-Error "Data directory not found at $DataDir"
    exit 1
}

Write-Host "Starting PostgreSQL..."
& $pgCtl -D $DataDir -l $logFile start | Out-Host

if ($LASTEXITCODE -ne 0) {
    Write-Warning "pg_ctl start returned non-zero exit code: $LASTEXITCODE"
}

Write-Host "Checking readiness..."
& $pgReady -h 127.0.0.1 -p 5432 | Out-Host

Write-Host "Checking API health..."
try {
    $health = Invoke-RestMethod -Uri $HealthUrl -Method Get -TimeoutSec 20
    $health | ConvertTo-Json -Depth 10 | Out-Host
} catch {
    Write-Warning "Health check failed: $($_.Exception.Message)"
}

Write-Host "Done. If storage is still in-memory-fallback, restart backend once and call health again."
