<#
.SYNOPSIS
    Grants the two roles cps-assess needs in a CUSTOMER tenant. BUILD_PLAN §13.5.

.DESCRIPTION
    Run this IN THE CUSTOMER'S TENANT, as their Global Administrator, AFTER they
    have accepted the consent link.

    Order matters and is not obvious: consent is what creates the enterprise
    application (service principal) in their tenant. Run this before consent and
    the lookup finds nothing, which surfaces as a confusing null reference
    rather than "you did these in the wrong order".

    Two assignments are made, and neither can be folded into the consent screen:

      1. Global Reader   — the directory role covering the compliance surface.
      2. Azure Reader    — at Tenant Root Group scope, for anything Azure.

    Both stay manual on purpose. Automating them needs a write scope on the
    consent screen, and a Global Administrator who meets an unexpected write
    permission stops and escalates — which costs about a week (§13.5).

    Everything here goes through Invoke-MgGraphRequest, so the only module
    required is Microsoft.Graph.Authentication. That matters when the person
    running it is the customer: asking them to install the full Microsoft.Graph
    meta-module (~40 modules, hundreds of megabytes, and the long-path problem
    in ASSESSMENT_RUNBOOK §1.3) to assign one role is not a reasonable ask.

.PARAMETER AppId
    The CPS collection application's client ID.

.PARAMETER SkipAzure
    Skip the Azure Reader assignment. Use for an M365-only engagement; the
    landing zone and governance collectors will be unavailable.

.EXAMPLE
    .\deploy\grant-customer-roles.ps1 -AppId eea17763-825a-42b1-b046-125d1a851ff3
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AppId,
    [switch]$SkipAzure
)

$ErrorActionPreference = 'Stop'

function Write-Step { param([string]$m) Write-Host "`n=== $m ===" -ForegroundColor Cyan }
function Write-Ok { param([string]$m) Write-Host "  $m" -ForegroundColor Green }
function Write-Note { param([string]$m) Write-Host "  $m" -ForegroundColor Yellow }
function Write-Bad { param([string]$m) Write-Host "  $m" -ForegroundColor Red }

# ---------------------------------------------------------------------------
Write-Step "Connect to the customer tenant"

Import-Module Microsoft.Graph.Authentication -ErrorAction Stop

# Directory.Read.All is not optional here. Without it the directoryRoles
# members collection returns EMPTY rather than erroring, the script concludes
# the role is unassigned, and the subsequent POST fails with
# "One or more added object references already exist" — a confusing 400 that
# looks like a bug but is Graph confirming the assignment was already there.
Connect-MgGraph -Scopes @(
    'Application.Read.All'
    'Directory.Read.All'
    'RoleManagement.ReadWrite.Directory'
) -NoWelcome

$context = Get-MgContext
$tenantId = $context.TenantId
$org = Invoke-MgGraphRequest -Method GET -Uri 'v1.0/organization'
$orgName = $org.value[0].displayName

Write-Ok "Signed in to $orgName ($tenantId) as $($context.Account)"
$confirm = Read-Host "  Grant CPS read access in THIS tenant? [y/N]"
if ($confirm -ne 'y') { Write-Bad "Aborted. Nothing was changed."; exit 1 }

# ---------------------------------------------------------------------------
Write-Step "1. Locate the CPS application"

$spResult = Invoke-MgGraphRequest -Method GET `
    -Uri "v1.0/servicePrincipals?`$filter=appId eq '$AppId'"
$sp = $spResult.value | Select-Object -First 1

if (-not $sp) {
    Write-Bad "No service principal for application $AppId in this tenant."
    Write-Note ""
    Write-Note "This almost always means admin consent has not been granted yet."
    Write-Note "Consent is what creates the enterprise application here."
    Write-Note ""
    Write-Note "Accept the consent link first, then re-run this script."
    Write-Note "Or grant consent directly:"
    Write-Host  "  https://login.microsoftonline.com/$tenantId/adminconsent?client_id=$AppId" -ForegroundColor White
    Disconnect-MgGraph | Out-Null
    exit 1
}
Write-Ok "Found '$($sp.displayName)' (object id $($sp.id))"

# ---------------------------------------------------------------------------
Write-Step "2. Global Reader directory role"

# Not every directory role is activated in every tenant. The directoryRoles
# collection contains only ACTIVATED roles, so in a tenant where nobody has
# ever used Global Reader this is empty, and the raw snippet fails on a null
# role id. Activating it from its template first is the fix, and is a no-op
# where it is already active.
$roles = Invoke-MgGraphRequest -Method GET `
    -Uri "v1.0/directoryRoles?`$filter=displayName eq 'Global Reader'"
$role = $roles.value | Select-Object -First 1

if (-not $role) {
    Write-Note "Global Reader is not activated in this tenant. Activating it."
    $templates = Invoke-MgGraphRequest -Method GET -Uri 'v1.0/directoryRoleTemplates'
    $template = $templates.value | Where-Object { $_.displayName -eq 'Global Reader' }
    if (-not $template) {
        Write-Bad "No Global Reader role template found. This tenant may not support it."
        Disconnect-MgGraph | Out-Null
        exit 1
    }
    $role = Invoke-MgGraphRequest -Method POST -Uri 'v1.0/directoryRoles' `
        -Body (@{ roleTemplateId = $template.id } | ConvertTo-Json)
    Write-Ok "Activated Global Reader"
}

# Ask from the service principal's side. Enumerating directoryRoles/{id}/members
# silently returns an empty collection when the signed-in session lacks
# directory read permission, which would make an existing assignment look absent.
$memberOf = Invoke-MgGraphRequest -Method GET -Uri "v1.0/servicePrincipals/$($sp.id)/memberOf"
$already = $memberOf.value | Where-Object { $_.displayName -eq 'Global Reader' }

if ($already) {
    Write-Ok "Already assigned - nothing to do."
}
else {
    try {
        Invoke-MgGraphRequest -Method POST `
            -Uri "v1.0/directoryRoles/$($role.id)/members/`$ref" `
            -Body (@{ "@odata.id" = "https://graph.microsoft.com/v1.0/directoryObjects/$($sp.id)" } | ConvertTo-Json)
        Write-Ok "Global Reader assigned to the CPS application"
    }
    catch {
        # Treated as success: Graph only says this when the membership exists.
        if ($_.Exception.Message -match 'already exist') {
            Write-Ok "Already assigned (confirmed by Graph) - nothing to do."
        }
        else { throw }
    }
}

# ---------------------------------------------------------------------------
Write-Step "3. Azure Reader at Tenant Root Group scope"

if ($SkipAzure) {
    Write-Note "Skipped. Azure landing zone and governance collectors will be unavailable."
}
else {
    $scope = "/providers/Microsoft.Management/managementGroups/$tenantId"
    $azCmd = Get-Command az -ErrorAction SilentlyContinue

    Write-Note "Reader must be at TENANT ROOT GROUP scope. Subscription-level Reader"
    Write-Note "makes management groups invisible and yields no landing zone"
    Write-Note "assessment at all - not a degraded one."
    Write-Note ""
    Write-Note "A Global Administrator has NO Azure resource access by default. If this"
    Write-Note "fails on authorisation, enable Entra admin centre -> Properties ->"
    Write-Note "'Access management for Azure resources', then re-run. It can be"
    Write-Note "switched back off afterwards."
    Write-Note ""

    if (-not $azCmd) {
        Write-Note "Azure CLI not found. Run this from any machine with az installed:"
        Write-Host "  az login --tenant $tenantId" -ForegroundColor White
        Write-Host "  az role assignment create --assignee $AppId --role Reader --scope `"$scope`"" -ForegroundColor White
    }
    else {
        $doAzure = Read-Host "  Attempt the Azure role assignment now? [y/N]"
        if ($doAzure -eq 'y') {
            az login --tenant $tenantId --only-show-errors | Out-Null
            az role assignment create `
                --assignee $AppId `
                --role "Reader" `
                --scope $scope `
                --only-show-errors
            if ($LASTEXITCODE -eq 0) { Write-Ok "Reader assigned at Tenant Root Group scope" }
            else { Write-Bad "Assignment failed - see the error above and the elevation note." }
        }
        else {
            Write-Note "Run this when ready:"
            Write-Host "  az role assignment create --assignee $AppId --role Reader --scope `"$scope`"" -ForegroundColor White
        }
    }
}

# ---------------------------------------------------------------------------
Write-Step "Done"
Write-Host "  Tell your CPS consultant, who will run the pre-flight health check."
Write-Host "  It probes all three auth tiers and reports exactly what is still missing."
Write-Host ""

Disconnect-MgGraph | Out-Null
