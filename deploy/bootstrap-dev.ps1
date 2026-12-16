<#
.SYNOPSIS
    Brings a fresh database up to a working development state.

.DESCRIPTION
    Run after setup-postgres.ps1 has created the role, the database and
    DATABASE_URL. Applies migrations, loads the reference content, and creates
    the break-glass superuser.

    Reference content is seeded rather than fixtured because it is maintained
    content, not test data: the canonical taxonomy, the jurisdictions and the
    industry list all have their own management commands so they can be
    re-seeded when the content changes (BUILD_PLAN §15).

.PARAMETER SkipSuperuser
    Do not create the local break-glass account. Staff sign in with Microsoft
    SSO; this account exists only for when the Entra tenant is unreachable.

.EXAMPLE
    .\deploy\bootstrap-dev.ps1
#>

[CmdletBinding()]
param(
    [switch]$SkipSuperuser,
    [string]$SuperuserName = "enrico",
    [string]$SuperuserEmail = "shilisiaenrico@gmail.com"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root "cpvenv\Scripts\python.exe"

function Write-Step { param([string]$m) Write-Host "`n=== $m ===" -ForegroundColor Cyan }
function Write-Ok { param([string]$m) Write-Host "  $m" -ForegroundColor Green }
function Write-Note { param([string]$m) Write-Host "  $m" -ForegroundColor Yellow }

Set-Location $root

if (-not (Test-Path $python)) {
    Write-Host "  cpvenv not found at $python" -ForegroundColor Red
    exit 1
}

# ---------------------------------------------------------------------------
Write-Step "Confirm the target database"

$check = & $python -c @"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings.dev')
django.setup()
from django.conf import settings
db = settings.DATABASES['default']
print(db['ENGINE'])
print(db['NAME'])
"@
$engine, $name = $check -split "`n"

Write-Host "  engine : $engine"
Write-Host "  name   : $name"

if ($engine -match 'sqlite') {
    Write-Host ""
    Write-Host "  DATABASE_URL is not set, so this would bootstrap SQLite." -ForegroundColor Red
    Write-Host "  Run .\deploy\setup-postgres.ps1 first." -ForegroundColor Red
    exit 1
}
Write-Ok "PostgreSQL target confirmed"

# ---------------------------------------------------------------------------
Write-Step "Apply migrations"
& $python manage.py migrate
if ($LASTEXITCODE -ne 0) { Write-Host "  migrate failed" -ForegroundColor Red; exit 1 }
Write-Ok "Schema created"

# ---------------------------------------------------------------------------
Write-Step "Seed reference content"

foreach ($command in @('seed_taxonomy', 'seed_jurisdictions', 'seed_industries')) {
    Write-Host "  $command" -ForegroundColor DarkGray
    & $python manage.py $command
    if ($LASTEXITCODE -ne 0) { Write-Host "  $command failed" -ForegroundColor Red; exit 1 }
}

# ---------------------------------------------------------------------------
Write-Step "Break-glass superuser"

if ($SkipSuperuser) {
    Write-Note "Skipped."
}
else {
    $exists = & $python -c @"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings.dev')
django.setup()
from apps.accounts.models import User
print('yes' if User.objects.filter(username='$SuperuserName').exists() else 'no')
"@
    if ($exists.Trim() -eq 'yes') {
        Write-Note "User '$SuperuserName' already exists - left alone."
    }
    else {
        $bytes = New-Object byte[] 18
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $password = ([Convert]::ToBase64String($bytes) -replace '[^a-zA-Z0-9]', '').Substring(0, 20)

        $env:DJANGO_SUPERUSER_PASSWORD = $password
        & $python manage.py createsuperuser --noinput --username $SuperuserName --email $SuperuserEmail
        $env:DJANGO_SUPERUSER_PASSWORD = $null

        Write-Ok "Created '$SuperuserName'"
        Write-Host ""
        Write-Host "  BREAK-GLASS CREDENTIALS - store these now, they are not shown again" -ForegroundColor Yellow
        Write-Host "    username : $SuperuserName" -ForegroundColor White
        Write-Host "    password : $password" -ForegroundColor White
        Write-Host "    sign in  : /admin/  (staff normally use Microsoft SSO)" -ForegroundColor White
    }
}

# ---------------------------------------------------------------------------
Write-Step "Bootstrap invitation for SSO"

# Accounts are provisioned only against an open invitation, so without this the
# first Microsoft sign-in is refused with "no open invitation on record" — which
# looks like a broken integration rather than the design working.
& $python -c @"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings.dev')
django.setup()
from apps.accounts.models import Invitation, Role, User
email = 'admin@m365ds414896.onmicrosoft.com'
inviter = User.objects.filter(is_superuser=True).first()
if inviter is None:
    print('  no superuser yet - skipped')
elif User.objects.filter(email__iexact=email).exists():
    print(f'  {email} already has an account')
else:
    inv, created = Invitation.objects.get_or_create(
        email=email, accepted_at=None,
        defaults={'role': Role.PLATFORM_ADMIN, 'invited_by': inviter},
    )
    print(f'  {"created" if created else "already present"}: {email} as Platform administrator')
"@

# ---------------------------------------------------------------------------
Write-Step "Verify"

& $python -c @"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings.dev')
django.setup()
from apps.taxonomy.models import CanonicalControl, CanonicalDomain
from apps.jurisdictions.models import Country, Regulation
from apps.customers.models import Industry
from apps.accounts.models import User, Invitation
print(f'  canonical domains  : {CanonicalDomain.objects.count()}')
print(f'  canonical controls : {CanonicalControl.objects.count()}')
print(f'  countries          : {Country.objects.count()}')
print(f'  regulations        : {Regulation.objects.count()}')
print(f'  industries         : {Industry.objects.count()}')
print(f'  users              : {User.objects.count()}')
print(f'  open invitations   : {Invitation.objects.filter(accepted_at=None).count()}')
"@

Write-Step "Done"
Write-Host "  Start the server:"
Write-Host "    .\cpvenv\Scripts\python.exe manage.py runserver 8000 --noreload" -ForegroundColor White
Write-Host ""
