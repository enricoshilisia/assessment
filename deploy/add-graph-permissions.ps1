<#
.SYNOPSIS
    Adds missing read-only Graph application permissions to the CPS collection app.

.DESCRIPTION
    Run this when a collector reports 403 for a scope the application was never
    granted. It compares the app's current requiredResourceAccess against the
    list cps-assess expects, adds only what is missing, and leaves everything
    else untouched.

    Adding a permission is not the same as consenting to it. Every tenant that
    has already consented must consent again before the new scope takes effect
    — including the CPS tenant. The script prints the consent URL at the end.

    Read-only throughout. BUILD_PLAN §13.7: a Global Administrator who meets an
    unexpected write permission on the consent screen stops and escalates, and
    that costs a week.

.PARAMETER AppId
    Client ID of the collection application (CPS_APP_ID).

.EXAMPLE
    .\deploy\add-graph-permissions.ps1 -AppId eea17763-825a-42b1-b046-125d1a851ff3
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AppId
)

$ErrorActionPreference = 'Stop'
$GRAPH_APP_ID = '00000003-0000-0000-c000-000000000000'

# Must stay in step with COLLECTION_APP_ROLES in setup-entra-apps.ps1.
$EXPECTED_ROLES = @(
    'Organization.Read.All'
    'Directory.Read.All'
    'Domain.Read.All'
    'Policy.Read.All'
    'RoleManagement.Read.Directory'
    'AuditLog.Read.All'
    'UserAuthenticationMethod.Read.All'
    'Reports.Read.All'
    'SecurityEvents.Read.All'
    'ThreatIndicators.Read.All'
    'Application.Read.All'
    'InformationProtectionPolicy.Read.All'
    'IdentityRiskyUser.Read.All'
    'AccessReview.Read.All'
    # Zero Trust: Devices, SecOps and Data pillars. All read-only.
    'ReportSettings.Read.All'
    'DeviceManagementConfiguration.Read.All'
    'DeviceManagementManagedDevices.Read.All'
    'DeviceManagementApps.Read.All'
    'DeviceManagementServiceConfig.Read.All'
    'SecurityIncident.Read.All'
    'SecurityIdentitiesHealth.Read.All'
    'SharePointTenantSettings.Read.All'
)

function Write-Step { param([string]$m) Write-Host "`n=== $m ===" -ForegroundColor Cyan }
function Write-Ok { param([string]$m) Write-Host "  $m" -ForegroundColor Green }
function Write-Note { param([string]$m) Write-Host "  $m" -ForegroundColor Yellow }

Import-Module Microsoft.Graph.Authentication -ErrorAction Stop
Connect-MgGraph -Scopes 'Application.ReadWrite.All' -NoWelcome

$context = Get-MgContext
Write-Ok "Signed in to tenant $($context.TenantId) as $($context.Account)"
Write-Note "The application must be edited in the tenant where it is REGISTERED."

# ---------------------------------------------------------------------------
Write-Step "Resolve the application"

$found = Invoke-MgGraphRequest -Method GET -Uri "v1.0/applications?`$filter=appId eq '$AppId'"
$app = $found.value | Select-Object -First 1
if (-not $app) {
    Write-Host "  Application $AppId is not registered in this tenant." -ForegroundColor Red
    Disconnect-MgGraph | Out-Null
    exit 1
}
Write-Ok "Found '$($app.displayName)'"

# ---------------------------------------------------------------------------
Write-Step "Compare against expected permissions"

$graphSp = (Invoke-MgGraphRequest -Method GET `
        -Uri "v1.0/servicePrincipals?`$filter=appId eq '$GRAPH_APP_ID'").value | Select-Object -First 1

# Map role value -> id once, so a mistyped name is caught here rather than
# silently producing a permission that never appears on the consent screen.
$roleIdByValue = @{}
foreach ($role in $graphSp.appRoles) {
    if ($role.isEnabled) { $roleIdByValue[$role.value] = $role.id }
}

$required = @($app.requiredResourceAccess)
$graphBlock = $required | Where-Object { $_.resourceAppId -eq $GRAPH_APP_ID } | Select-Object -First 1
$existingIds = @()
if ($graphBlock) { $existingIds = @($graphBlock.resourceAccess | ForEach-Object { $_.id }) }

$toAdd = @()
foreach ($value in $EXPECTED_ROLES) {
    $id = $roleIdByValue[$value]
    if (-not $id) { Write-Note "Graph role '$value' not found - skipped."; continue }
    if ($existingIds -contains $id) { Write-Host "  present : $value" -ForegroundColor DarkGray; continue }
    Write-Ok "missing : $value"
    $toAdd += @{ id = $id; type = 'Role' }
}

if ($toAdd.Count -eq 0) {
    Write-Step "Nothing to do"
    Write-Host "  The application already requests every expected permission."
    Disconnect-MgGraph | Out-Null
    exit 0
}

# ---------------------------------------------------------------------------
Write-Step "Add $($toAdd.Count) permission(s)"

$newAccess = @()
if ($graphBlock) { $newAccess += @($graphBlock.resourceAccess) }
$newAccess += $toAdd

# Preserve every non-Graph resource (Exchange.ManageAsApp for Tier B lives here).
$otherResources = @($required | Where-Object { $_.resourceAppId -ne $GRAPH_APP_ID })
$payload = @{
    requiredResourceAccess = @(
        @{ resourceAppId = $GRAPH_APP_ID; resourceAccess = $newAccess }
    ) + $otherResources
}

Invoke-MgGraphRequest -Method PATCH -Uri "v1.0/applications/$($app.id)" `
    -Body ($payload | ConvertTo-Json -Depth 6)

Write-Ok "Application updated"

# ---------------------------------------------------------------------------
Write-Step "Re-consent required"

Write-Note "Adding a permission does not grant it. Every tenant that has already"
Write-Note "consented must accept the new scope, or the collectors keep returning 403."
Write-Host ""
Write-Host "  This tenant:" -ForegroundColor White
Write-Host "  https://login.microsoftonline.com/$($context.TenantId)/adminconsent?client_id=$AppId" -ForegroundColor White
Write-Host ""
Write-Note "For customer tenants, re-issue a consent link from the engagement page."

Disconnect-MgGraph | Out-Null
