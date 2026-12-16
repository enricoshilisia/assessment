<#
.SYNOPSIS
    Registers the two Entra applications cps-assess needs. BUILD_PLAN §13.

.DESCRIPTION
    TWO applications, deliberately separate:

      A. "CPS Assess - Staff SSO"    single-tenant, delegated.
         Proves who a CPS consultant is. Its secret grants nothing but identity.

      B. "CPS Assess - Collection"   multi-tenant, application permissions.
         Reads every customer tenant that has consented. Its secret is the
         single most sensitive credential the platform holds (§13.7).

    Keeping them apart means a leaked staff-SSO secret cannot read customer
    data, and the two rotate on different cadences.

    Run this ONCE, in the CPS tenant, as a Global Administrator.
    Run it from a NON-ELEVATED PowerShell 7 session — elevated sessions handle
    the browser handoff badly (ASSESSMENT_RUNBOOK §3.3).

.PARAMETER BaseUrl
    Where the platform is reachable. Redirect URIs are derived from it.
    Use http://localhost:8000 for local development.

.PARAMETER SkipCertificate
    Skip Tier B certificate generation. Purview and Exchange collectors will be
    unavailable until a certificate exists, and will degrade cleanly rather
    than fail the run.

.EXAMPLE
    .\deploy\setup-entra-apps.ps1 -BaseUrl "http://localhost:8000"
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BaseUrl,
    [string]$StaffAppName = "CPS Assess - Staff SSO",
    [string]$CollectionAppName = "CPS Assess - Collection",
    [int]$SecretMonths = 12,
    [switch]$SkipCertificate
)

$ErrorActionPreference = 'Stop'

$GRAPH_APP_ID = '00000003-0000-0000-c000-000000000000'
$EXO_APP_ID = '00000002-0000-0ff1-ce00-000000000000'

# Read-only, every one of them. BUILD_PLAN §13.7: a Global Admin who meets an
# unexpected write permission on the consent screen will stop and escalate,
# and that costs a week.
$COLLECTION_APP_ROLES = @(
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
    # Entra ID P2 surfaces. Absent these the collectors return 403 rather than
    # degrading, because Graph cannot distinguish "unlicensed" from "unscoped".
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

function Write-Step { param([string]$Message) Write-Host "`n=== $Message ===" -ForegroundColor Cyan }
function Write-Ok { param([string]$Message) Write-Host "  $Message" -ForegroundColor Green }
function Write-Note { param([string]$Message) Write-Host "  $Message" -ForegroundColor Yellow }

# ---------------------------------------------------------------------------
Write-Step "Connecting to Microsoft Graph"

Import-Module Microsoft.Graph.Authentication -ErrorAction Stop
Import-Module Microsoft.Graph.Applications -ErrorAction Stop

Connect-MgGraph -Scopes @(
    'Application.ReadWrite.All'
    'AppRoleAssignment.ReadWrite.All'
    'Directory.ReadWrite.All'
) -NoWelcome

$context = Get-MgContext
$tenantId = $context.TenantId
Write-Ok "Signed in to tenant $tenantId as $($context.Account)"

# Sanity check before creating anything in the wrong place. The runbook's §2
# one-folder-per-engagement rule exists because of exactly this failure mode.
$org = Invoke-MgGraphRequest -Method GET -Uri 'v1.0/organization'
$orgName = $org.value[0].displayName
Write-Note "Tenant: $orgName ($tenantId)"
$confirm = Read-Host "  Is this the CPS tenant? Applications will be created here. [y/N]"
if ($confirm -ne 'y') { Write-Host "Aborted. Nothing was created." -ForegroundColor Red; exit 1 }

$staffRedirect = "$($BaseUrl.TrimEnd('/'))/oidc/callback/"
$consentRedirect = "$($BaseUrl.TrimEnd('/'))/connections/consent/callback/"

# ---------------------------------------------------------------------------
Write-Step "A. Staff SSO application (single-tenant, delegated)"

$staffApp = Get-MgApplication -Filter "displayName eq '$StaffAppName'" -ErrorAction SilentlyContinue
if ($staffApp) {
    Write-Note "Already exists (appId $($staffApp.AppId)). Reusing; a new secret will be issued."
}
else {
    $staffApp = New-MgApplication -BodyParameter @{
        displayName    = $StaffAppName
        signInAudience = 'AzureADMyOrg'      # CPS staff only
        web            = @{
            redirectUris          = @($staffRedirect)
            implicitGrantSettings = @{ enableIdTokenIssuance = $false }
        }
        requiredResourceAccess = @(
            @{
                resourceAppId  = $GRAPH_APP_ID
                resourceAccess = @(
                    # openid / profile / email / User.Read — delegated, the
                    # minimum needed to establish who is signing in.
                    @{ id = '37f7f235-527c-4136-accd-4a02d197296e'; type = 'Scope' }
                    @{ id = '14dad69e-099b-42c9-810b-d002981feec1'; type = 'Scope' }
                    @{ id = '64a6cdd6-aab1-4aaf-94b8-3cc8405e90d0'; type = 'Scope' }
                    @{ id = 'e1fe6dd8-ba31-4d61-89e7-88639da4683d'; type = 'Scope' }
                )
            }
        )
    }
    Write-Ok "Created $StaffAppName"
}

$staffSecret = Add-MgApplicationPassword -ApplicationId $staffApp.Id -PasswordCredential @{
    displayName = "cps-assess staff sso $(Get-Date -Format 'yyyy-MM-dd')"
    endDateTime = (Get-Date).AddMonths($SecretMonths)
}
Write-Ok "Issued client secret, expires $($staffSecret.EndDateTime.ToString('yyyy-MM-dd'))"
Write-Ok "Redirect URI: $staffRedirect"

# ---------------------------------------------------------------------------
Write-Step "B. Collection application (multi-tenant, app-only)"

$collectionApp = Get-MgApplication -Filter "displayName eq '$CollectionAppName'" -ErrorAction SilentlyContinue
if ($collectionApp) {
    Write-Note "Already exists (appId $($collectionApp.AppId)). Reusing; a new secret will be issued."
}
else {
    # Resolve app role IDs from the Graph service principal rather than
    # hardcoding GUIDs — a mistyped GUID fails silently at consent time.
    $graphSp = Get-MgServicePrincipal -Filter "appId eq '$GRAPH_APP_ID'"
    $resourceAccess = @()
    foreach ($roleValue in $COLLECTION_APP_ROLES) {
        $role = $graphSp.AppRoles | Where-Object { $_.Value -eq $roleValue -and $_.IsEnabled }
        if (-not $role) { Write-Note "Graph app role '$roleValue' not found - skipped."; continue }
        $resourceAccess += @{ id = $role.Id; type = 'Role' }
    }
    Write-Ok "Resolved $($resourceAccess.Count) of $($COLLECTION_APP_ROLES.Count) Graph application roles"

    $required = @(@{ resourceAppId = $GRAPH_APP_ID; resourceAccess = $resourceAccess })

    # Tier B: the compliance surface behind Connect-IPPSSession requires
    # Exchange.ManageAsApp plus certificate auth (§13.2).
    if (-not $SkipCertificate) {
        $exoSp = Get-MgServicePrincipal -Filter "appId eq '$EXO_APP_ID'" -ErrorAction SilentlyContinue
        if ($exoSp) {
            $manageAsApp = $exoSp.AppRoles | Where-Object { $_.Value -eq 'Exchange.ManageAsApp' }
            if ($manageAsApp) {
                $required += @{
                    resourceAppId  = $EXO_APP_ID
                    resourceAccess = @(@{ id = $manageAsApp.Id; type = 'Role' })
                }
                Write-Ok "Added Exchange.ManageAsApp for the Tier B sidecar"
            }
        }
        else {
            Write-Note "Exchange Online service principal not found - Tier B role not requested."
        }
    }

    $collectionApp = New-MgApplication -BodyParameter @{
        displayName            = $CollectionAppName
        signInAudience         = 'AzureADMultipleOrgs'   # customers consent to this
        web                    = @{ redirectUris = @($consentRedirect) }
        requiredResourceAccess = $required
    }
    Write-Ok "Created $CollectionAppName (multi-tenant)"
}

$collectionSecret = Add-MgApplicationPassword -ApplicationId $collectionApp.Id -PasswordCredential @{
    displayName = "cps-assess collection $(Get-Date -Format 'yyyy-MM-dd')"
    endDateTime = (Get-Date).AddMonths($SecretMonths)
}
Write-Ok "Issued client secret, expires $($collectionSecret.EndDateTime.ToString('yyyy-MM-dd'))"
Write-Ok "Consent redirect URI: $consentRedirect"

# ---------------------------------------------------------------------------
$certPath = $null
if (-not $SkipCertificate) {
    Write-Step "Tier B certificate"

    # One certificate serves every customer, because it authenticates the
    # application rather than the tenant (§13.2). In production the private key
    # belongs in Key Vault; this local file is for development only.
    $cert = New-SelfSignedCertificate `
        -Subject "CN=cps-assess-exo" `
        -CertStoreLocation "Cert:\CurrentUser\My" `
        -KeyExportPolicy Exportable `
        -KeySpec Signature `
        -KeyLength 2048 `
        -NotAfter (Get-Date).AddYears(1)

    $certDir = Join-Path $PSScriptRoot 'certs'
    New-Item -ItemType Directory -Force -Path $certDir | Out-Null
    $certPath = Join-Path $certDir 'cps-assess-exo.cer'
    Export-Certificate -Cert $cert -FilePath $certPath -Force | Out-Null

    $pfxPassword = ConvertTo-SecureString -String ([guid]::NewGuid().ToString()) -Force -AsPlainText
    $pfxPath = Join-Path $certDir 'cps-assess-exo.pfx'
    Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $pfxPassword -Force | Out-Null

    Update-MgApplication -ApplicationId $collectionApp.Id -KeyCredentials @(
        @{
            type        = 'AsymmetricX509Cert'
            usage       = 'Verify'
            key         = [System.Convert]::FromBase64String(
                [System.Convert]::ToBase64String($cert.GetRawCertData()))
            displayName = 'CN=cps-assess-exo'
        }
    )
    Write-Ok "Certificate uploaded, thumbprint $($cert.Thumbprint)"
    Write-Note "Private key written to $pfxPath - move it to Key Vault and delete the local copy."
    Write-Note ".gitignore already excludes *.pfx and *.cer. Do not commit them."
}

# ---------------------------------------------------------------------------
Write-Step "Grant admin consent in the CPS tenant"

Write-Note "The collection app requests application permissions. Grant consent once, here:"
Write-Host "  https://login.microsoftonline.com/$tenantId/adminconsent?client_id=$($collectionApp.AppId)" -ForegroundColor White
Write-Note "Customers grant their own consent later through a link the platform generates."

# ---------------------------------------------------------------------------
Write-Step "Add these to .env"

$envBlock = @"

# --- CPS staff SSO (Entra ID) -------------------------------------------
OIDC_RP_CLIENT_ID=$($staffApp.AppId)
OIDC_RP_CLIENT_SECRET=$($staffSecret.SecretText)
OIDC_TENANT_ID=$tenantId

# --- CPS multi-tenant collection application (BUILD_PLAN §13) -----------
CPS_APP_ID=$($collectionApp.AppId)
CPS_APP_SECRET=$($collectionSecret.SecretText)
CONSENT_REDIRECT_URI=$consentRedirect
"@

Write-Host $envBlock -ForegroundColor White

$outFile = Join-Path $PSScriptRoot 'entra-apps.env'
$envBlock | Set-Content -Path $outFile -Encoding UTF8
Write-Note "Also written to $outFile"
Write-Note "Secrets are shown ONCE. Copy them into .env now, then delete entra-apps.env."

Write-Step "Next"
Write-Host "  1. Paste the block above into .env (replacing the blank OIDC_/CPS_ lines)"
Write-Host "  2. Delete deploy\entra-apps.env"
Write-Host "  3. Restart the server"
Write-Host "  4. Sign in at $BaseUrl/accounts/login/ with your CPS work account"
Write-Host ""

Disconnect-MgGraph | Out-Null
