<#
.SYNOPSIS
    Creates the cps_assess PostgreSQL role and database, and points .env at it.

.DESCRIPTION
    BUILD_PLAN §3 targets PostgreSQL 16+ in production. Local development ran on
    SQLite, which fails under the collector runner: collectors execute
    concurrently within a service, and SQLite permits only one writer, so a
    collection run or a health check surfaces "database is locked".

    Prompts for the postgres superuser password rather than taking it as a
    parameter, so it never lands in shell history or a transcript.

    Creates:
      role      cps_assess   with a generated password
      database  cps_assess   owned by that role

    Then writes DATABASE_URL into .env. Idempotent — safe to re-run; the role
    password is rotated on each run and .env updated to match.

.PARAMETER PgBin
    PostgreSQL bin directory. Defaults to the newest installed version.

.PARAMETER Port
    Server port. Default 5432.

.EXAMPLE
    .\deploy\setup-postgres.ps1
#>

[CmdletBinding()]
param(
    [string]$PgBin,
    [int]$Port = 5432,
    [string]$DbName = "cps_assess",
    [string]$DbUser = "cps_assess"
)

$ErrorActionPreference = 'Stop'

function Write-Step { param([string]$m) Write-Host "`n=== $m ===" -ForegroundColor Cyan }
function Write-Ok { param([string]$m) Write-Host "  $m" -ForegroundColor Green }
function Write-Note { param([string]$m) Write-Host "  $m" -ForegroundColor Yellow }

# ---------------------------------------------------------------------------
Write-Step "Locate PostgreSQL"

if (-not $PgBin) {
    $candidates = Get-ChildItem "C:\Program Files\PostgreSQL" -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -match '^\d+$' } |
        Sort-Object { [int]$_.Name } -Descending
    foreach ($c in $candidates) {
        if (Test-Path (Join-Path $c.FullName "bin\psql.exe")) { $PgBin = Join-Path $c.FullName "bin"; break }
    }
}
if (-not $PgBin -or -not (Test-Path (Join-Path $PgBin "psql.exe"))) {
    Write-Host "  psql.exe not found. Pass -PgBin explicitly." -ForegroundColor Red
    exit 1
}
$psql = Join-Path $PgBin "psql.exe"
Write-Ok "Using $psql"

if (-not (Test-NetConnection -ComputerName localhost -Port $Port -InformationLevel Quiet -WarningAction SilentlyContinue)) {
    Write-Host "  Nothing is listening on port $Port. Is the service running?" -ForegroundColor Red
    exit 1
}
Write-Ok "Server reachable on port $Port"

# ---------------------------------------------------------------------------
Write-Step "Superuser credentials"

Write-Note "This is the 'postgres' password set when PostgreSQL was installed."
$secure = Read-Host "  postgres password" -AsSecureString
$superPassword = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
)
if (-not $superPassword) { Write-Host "  No password entered." -ForegroundColor Red; exit 1 }

$env:PGPASSWORD = $superPassword
$check = & $psql -U postgres -h localhost -p $Port -d postgres -tAc "SELECT 1;" 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "  Could not authenticate:" -ForegroundColor Red
    Write-Host "  $check" -ForegroundColor Red
    $env:PGPASSWORD = $null
    exit 1
}
Write-Ok "Authenticated as postgres"

# ---------------------------------------------------------------------------
Write-Step "Create role and database"

# Generated rather than chosen: this password only ever lives in .env, and
# nobody needs to type it.
$bytes = New-Object byte[] 24
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$dbPassword = ([Convert]::ToBase64String($bytes) -replace '[^a-zA-Z0-9]', '').Substring(0, 28)

# Escape single quotes for the SQL literal.
$escaped = $dbPassword.Replace("'", "''")

$roleExists = & $psql -U postgres -h localhost -p $Port -d postgres -tAc `
    "SELECT 1 FROM pg_roles WHERE rolname = '$DbUser';"
if ($roleExists.Trim() -eq "1") {
    & $psql -U postgres -h localhost -p $Port -d postgres -c `
        "ALTER ROLE $DbUser WITH LOGIN PASSWORD '$escaped';" | Out-Null
    Write-Ok "Role '$DbUser' already existed - password rotated"
}
else {
    & $psql -U postgres -h localhost -p $Port -d postgres -c `
        "CREATE ROLE $DbUser WITH LOGIN PASSWORD '$escaped';" | Out-Null
    Write-Ok "Role '$DbUser' created"
}

# CREATEDB lets pytest-django build and drop its test database without needing
# the superuser account in day-to-day work.
& $psql -U postgres -h localhost -p $Port -d postgres -c "ALTER ROLE $DbUser CREATEDB;" | Out-Null
Write-Ok "Granted CREATEDB (pytest-django needs it for the test database)"

$dbExists = & $psql -U postgres -h localhost -p $Port -d postgres -tAc `
    "SELECT 1 FROM pg_database WHERE datname = '$DbName';"
if ($dbExists.Trim() -eq "1") {
    Write-Note "Database '$DbName' already exists - left as is"
}
else {
    & $psql -U postgres -h localhost -p $Port -d postgres -c `
        "CREATE DATABASE $DbName OWNER $DbUser ENCODING 'UTF8';" | Out-Null
    Write-Ok "Database '$DbName' created"
}

& $psql -U postgres -h localhost -p $Port -d postgres -c `
    "GRANT ALL PRIVILEGES ON DATABASE $DbName TO $DbUser;" | Out-Null

# Django creates tables in the public schema; on PostgreSQL 15+ that is no
# longer world-writable, so ownership has to be explicit.
& $psql -U postgres -h localhost -p $Port -d $DbName -c `
    "GRANT ALL ON SCHEMA public TO $DbUser; ALTER SCHEMA public OWNER TO $DbUser;" | Out-Null
Write-Ok "Schema ownership granted"

$env:PGPASSWORD = $null

# ---------------------------------------------------------------------------
Write-Step "Verify as the application role"

$env:PGPASSWORD = $dbPassword
$verify = & $psql -U $DbUser -h localhost -p $Port -d $DbName -tAc "SELECT current_database(), current_user;" 2>&1
$env:PGPASSWORD = $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "  Application role could not connect: $verify" -ForegroundColor Red
    exit 1
}
Write-Ok "Connected as $($verify.Trim())"

# ---------------------------------------------------------------------------
Write-Step "Update .env"

$envPath = Join-Path (Split-Path $PSScriptRoot -Parent) ".env"
$url = "postgres://${DbUser}:${dbPassword}@localhost:${Port}/${DbName}"

if (Test-Path $envPath) {
    $content = Get-Content $envPath
    if ($content -match '^DATABASE_URL=') {
        $content = $content -replace '^DATABASE_URL=.*', "DATABASE_URL=$url"
    }
    else {
        $content += ""
        $content += "# PostgreSQL (BUILD_PLAN §3). SQLite cannot serve the concurrent"
        $content += "# collector writes - it surfaces as 'database is locked'."
        $content += "DATABASE_URL=$url"
    }
    $content | Set-Content $envPath -Encoding UTF8
    Write-Ok "DATABASE_URL written to .env"
}
else {
    Write-Note ".env not found. Add this line yourself:"
    Write-Host "  DATABASE_URL=$url" -ForegroundColor White
}

# ---------------------------------------------------------------------------
Write-Step "Next"
Write-Host "  .\cpvenv\Scripts\python.exe manage.py migrate"
Write-Host "  .\cpvenv\Scripts\python.exe manage.py seed_taxonomy"
Write-Host "  .\cpvenv\Scripts\python.exe manage.py seed_jurisdictions"
Write-Host "  .\cpvenv\Scripts\python.exe manage.py seed_industries"
Write-Host "  .\cpvenv\Scripts\python.exe manage.py createsuperuser"
Write-Host ""
Write-Note "The existing SQLite data is NOT migrated. Customers, tenants and"
Write-Note "collection runs start empty; consent already granted in the customer"
Write-Note "tenant remains valid and can simply be re-recorded."
Write-Host ""
