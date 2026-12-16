<#
.SYNOPSIS
    Collects Exchange Online and Defender for Office 365 security configuration
    and emits one JSON object to stdout.

.DESCRIPTION
    BUILD_PLAN §13.3. Connects, runs read-only Get-* cmdlets, emits JSON and
    disconnects. NO logic, NO scoring — all of that stays in Python.

    Separate from collect_mailboxes.ps1 deliberately: mailbox statistics are
    slow on a large tenant, and a security assessment must not wait on, or fail
    with, a per-mailbox inventory.

    Each area is wrapped independently. The Safe Links, Safe Attachments and
    ATP cmdlets exist only where Defender for Office 365 is licensed; their
    absence is recorded as `unavailable`, never as an empty configuration.

.NOTES
    Anything written to stdout other than the final JSON object breaks the
    caller's json.loads(). Diagnostics go to stderr via Write-Error.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$AppId,
    [Parameter(Mandatory = $true)][string]$Organization,
    [string]$CertificateThumbprint,
    [string]$CertificatePath,
    [string]$CertificatePassword,
    [string]$ModulePath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$InformationPreference = 'SilentlyContinue'

if ($ModulePath -and (Test-Path $ModulePath)) {
    $env:PSModulePath = $ModulePath + [IO.Path]::PathSeparator + $env:PSModulePath
}

$result = [ordered]@{
    collected_at           = (Get-Date).ToUniversalTime().ToString('o')
    organization           = $Organization

    # Defender for Office 365
    atp_policy             = $null
    safe_links_policies    = @()
    safe_links_rules       = @()
    safe_attachment_policies = @()
    safe_attachment_rules  = @()
    preset_policy_rules    = @()

    # Exchange Online Protection
    anti_phish_policies    = @()
    outbound_spam_policies = @()
    dkim_configs           = @()
    accepted_domains       = @()

    # Organisation hardening
    transport_config       = $null
    organization_config    = $null
    external_in_outlook    = @()
    irm_config             = $null

    # Sovereignty: provider access and customer-held keys
    data_encryption_policies = @()
    m365_encryption_policies = @()

    unavailable            = @()
    errors                 = @()
}

function Add-Area {
    param([string]$Area, [scriptblock]$Action)
    try {
        & $Action
    }
    catch {
        $message = $_.Exception.Message
        if ($message -match 'is not recognized as a name of a cmdlet') {
            $result.unavailable += [ordered]@{
                area   = $Area
                reason = "Cmdlet not available in this tenant — typically Defender for Office 365 is not licensed."
            }
        }
        else {
            $result.errors += [ordered]@{ area = $Area; message = $message }
            Write-Error "[$Area] $message" -ErrorAction Continue
        }
    }
}

# ---------------------------------------------------------------------------
# Connect
# ---------------------------------------------------------------------------
try {
    Import-Module ExchangeOnlineManagement -ErrorAction Stop

    $connectArgs = @{
        AppId        = $AppId
        Organization = $Organization
        ShowBanner   = $false
        ErrorAction  = 'Stop'
    }
    if ($CertificateThumbprint) {
        $connectArgs['CertificateThumbprint'] = $CertificateThumbprint
    }
    elseif ($CertificatePath) {
        $connectArgs['CertificateFilePath'] = $CertificatePath
        if ($CertificatePassword) {
            $connectArgs['CertificatePassword'] =
                ConvertTo-SecureString -String $CertificatePassword -AsPlainText -Force
        }
    }
    else {
        throw "No certificate supplied. Pass -CertificateThumbprint or -CertificatePath."
    }

    Connect-ExchangeOnline @connectArgs -WarningAction SilentlyContinue | Out-Null
}
catch {
    $result.errors += [ordered]@{ area = 'connect'; message = $_.Exception.Message }
    $result | ConvertTo-Json -Depth 6 -Compress
    exit 1
}

# ---------------------------------------------------------------------------
# Defender for Office 365
# ---------------------------------------------------------------------------
Add-Area 'atp_policy' {
    $result.atp_policy = Get-AtpPolicyForO365 |
        Select-Object EnableATPForSPOTeamsODB, EnableSafeDocs, AllowSafeDocsOpen
}

Add-Area 'safe_links_policies' {
    $result.safe_links_policies = @(
        Get-SafeLinksPolicy | Select-Object Name, EnableSafeLinksForEmail, EnableSafeLinksForTeams,
                                            EnableSafeLinksForOffice, TrackClicks, AllowClickThrough,
                                            ScanUrls, EnableForInternalSenders, DeliverMessageAfterScan
    )
}

Add-Area 'safe_links_rules' {
    $result.safe_links_rules = @(Get-SafeLinksRule | Select-Object Name, SafeLinksPolicy, State)
}

Add-Area 'safe_attachment_policies' {
    $result.safe_attachment_policies = @(
        Get-SafeAttachmentPolicy | Select-Object Name, Enable, @{n = 'Action'; e = { [string]$_.Action } }
    )
}

Add-Area 'safe_attachment_rules' {
    $result.safe_attachment_rules = @(
        Get-SafeAttachmentRule | Select-Object Name, SafeAttachmentPolicy, State
    )
}

Add-Area 'preset_policy_rules' {
    # Standard and Strict preset security policies apply Safe Links and Safe
    # Attachments without any custom policy existing at all.
    $result.preset_policy_rules = @(
        Get-ATPProtectionPolicyRule | Select-Object Identity, State
    )
}

# ---------------------------------------------------------------------------
# Exchange Online Protection
# ---------------------------------------------------------------------------
Add-Area 'anti_phish_policies' {
    $result.anti_phish_policies = @(
        Get-AntiPhishPolicy | Select-Object Name, IsDefault, Enabled, EnableSpoofIntelligence,
                                            EnableMailboxIntelligence, EnableMailboxIntelligenceProtection,
                                            EnableTargetedUserProtection, EnableOrganizationDomainsProtection,
                                            EnableTargetedDomainsProtection, EnableFirstContactSafetyTips,
                                            PhishThresholdLevel, HonorDmarcPolicy
    )
}

Add-Area 'outbound_spam_policies' {
    $result.outbound_spam_policies = @(
        Get-HostedOutboundSpamFilterPolicy | Select-Object Name, IsDefault,
                                                           @{n = 'AutoForwardingMode'; e = { [string]$_.AutoForwardingMode } }
    )
}

Add-Area 'dkim_configs' {
    $result.dkim_configs = @(Get-DkimSigningConfig | Select-Object Domain, Enabled, @{n = 'Status'; e = { [string]$_.Status } })
}

Add-Area 'accepted_domains' {
    $result.accepted_domains = @(
        Get-AcceptedDomain | Select-Object @{n = 'DomainName'; e = { [string]$_.DomainName } },
                                           @{n = 'DomainType'; e = { [string]$_.DomainType } }, Default
    )
}

# ---------------------------------------------------------------------------
# Organisation hardening
# ---------------------------------------------------------------------------
Add-Area 'transport_config' {
    $result.transport_config = Get-TransportConfig | Select-Object SmtpClientAuthenticationDisabled
}

Add-Area 'organization_config' {
    $result.organization_config = Get-OrganizationConfig |
        Select-Object AuditDisabled, OAuth2ClientProfileEnabled, MailTipsExternalRecipientsTipsEnabled,
                      CustomerLockBoxEnabled
}

Add-Area 'external_in_outlook' {
    $result.external_in_outlook = @(Get-ExternalInOutlook | Select-Object Identity, Enabled)
}

Add-Area 'irm_config' {
    $result.irm_config = Get-IRMConfiguration |
        Select-Object AzureRMSLicensingEnabled, InternalLicensingEnabled, SimplifiedClientAccessEnabled
}

# ---------------------------------------------------------------------------
# Sovereignty — customer-held keys
# ---------------------------------------------------------------------------
Add-Area 'data_encryption_policies' {
    # Customer Key for Exchange: mailbox data encrypted under keys in the
    # customer's own Key Vaults.
    $result.data_encryption_policies = @(
        Get-DataEncryptionPolicy | Select-Object Name, Enabled, @{n = 'State'; e = { [string]$_.State } }
    )
}

Add-Area 'm365_encryption_policies' {
    $result.m365_encryption_policies = @(
        Get-M365DataAtRestEncryptionPolicy | Select-Object Name, Enabled
    )
}

# ---------------------------------------------------------------------------
# Emit
# ---------------------------------------------------------------------------
try { Disconnect-ExchangeOnline -Confirm:$false -ErrorAction SilentlyContinue | Out-Null } catch { }

$result | ConvertTo-Json -Depth 6 -Compress
