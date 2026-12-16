<#
.SYNOPSIS
    Adds a base URL's redirect URIs to both cps-assess Entra applications.

.DESCRIPTION
    Entra matches redirect URIs by exact string, so every host the console is
    reachable on needs registering. Existing URIs are PRESERVED — the console
    typically needs to work on localhost and through a tunnel at the same time,
    and replacing the list breaks whichever one you are not currently using.

    Free ngrok URLs change on every restart, so expect to re-run this. Claiming
    the one free static domain on the ngrok dashboard avoids that entirely.

    Uses Invoke-MgGraphRequest, so only Microsoft.Graph.Authentication is needed.

.PARAMETER BaseUrl
    e.g. https://e3c1-105-27-123-2.ngrok-free.app

.PARAMETER StaffAppId
    Client ID of the staff SSO application (OIDC_RP_CLIENT_ID).

.PARAMETER CollectionAppId
    Client ID of the collection application (CPS_APP_ID).

.EXAMPLE
    .\deploy\add-redirect-uris.ps1 `
        -BaseUrl "https://e3c1-105-27-123-2.ngrok-free.app" `
        -StaffAppId c4e22209-f5f4-451b-8e9c-8512ad6fe9a7 `
        -CollectionAppId eea17763-825a-42b1-b046-125d1a851ff3
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BaseUrl,
    [Parameter(Mandatory = $true)][string]$StaffAppId,
    [Parameter(Mandatory = $true)][string]$CollectionAppId
)

$ErrorActionPreference = 'Stop'

function Write-Step { param([string]$m) Write-Host "`n=== $m ===" -ForegroundColor Cyan }
function Write-Ok { param([string]$m) Write-Host "  $m" -ForegroundColor Green }
function Write-Note { param([string]$m) Write-Host "  $m" -ForegroundColor Yellow }

$base = $BaseUrl.TrimEnd('/')
$staffUri = "$base/oidc/callback/"
$consentUri = "$base/connections/consent/callback/"

Import-Module Microsoft.Graph.Authentication -ErrorAction Stop
Connect-MgGraph -Scopes 'Application.ReadWrite.All' -NoWelcome

$context = Get-MgContext
Write-Ok "Signed in to tenant $($context.TenantId) as $($context.Account)"

function Add-RedirectUri {
    param([string]$AppId, [string]$Uri, [string]$Label)

    $result = Invoke-MgGraphRequest -Method GET `
        -Uri "v1.0/applications?`$filter=appId eq '$AppId'"
    $app = $result.value | Select-Object -First 1
    if (-not $app) {
        Write-Note "$Label - application $AppId not found in this tenant. Skipped."
        return
    }

    $existing = @()
    if ($app.web -and $app.web.redirectUris) { $existing = @($app.web.redirectUris) }

    if ($existing -contains $Uri) {
        Write-Ok "$Label - already registered: $Uri"
        return
    }

    $updated = @($existing + $Uri | Select-Object -Unique)
    Invoke-MgGraphRequest -Method PATCH -Uri "v1.0/applications/$($app.id)" `
        -Body (@{ web = @{ redirectUris = $updated } } | ConvertTo-Json -Depth 5)

    Write-Ok "$Label - added: $Uri"
    Write-Note "   now has $($updated.Count) redirect URI(s)"
}

Write-Step "Staff SSO application"
Add-RedirectUri -AppId $StaffAppId -Uri $staffUri -Label "Staff SSO"

Write-Step "Collection application"
Add-RedirectUri -AppId $CollectionAppId -Uri $consentUri -Label "Consent callback"

Write-Step "Done"
Write-Host "  Changes can take a few seconds to propagate. If the first sign-in"
Write-Host "  still reports AADSTS50011, wait and retry before re-running."
Write-Host ""

Disconnect-MgGraph | Out-Null
