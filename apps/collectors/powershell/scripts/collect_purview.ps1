<#
.SYNOPSIS
    Collects the Microsoft Purview compliance configuration and emits one JSON
    object to stdout.

.DESCRIPTION
    BUILD_PLAN §13.3. This script connects, runs cmdlets, emits JSON and
    disconnects. It contains NO logic, NO formatting and NO scoring — all of
    that stays in Python.

    Each area is wrapped independently. Purview cmdlet availability varies by
    licence (E3 vs E5), by tenant, and over time as Microsoft moves capability
    around. A tenant without Insider Risk must still return labels and DLP, so
    one missing cmdlet degrades that area only and is reported in `errors`.

    Authentication is certificate-based app-only (Tier B). One certificate
    serves every customer because it authenticates the application rather than
    the tenant.

.NOTES
    Anything written to stdout other than the final JSON object will break the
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
# ExchangeOnlineManagement writes chatter such as "WARNING: Force Validate not
# set" that lands on stdout and would sit in front of the JSON. The caller also
# extracts the last JSON object defensively, but silencing it here keeps the
# output clean for anyone running the script by hand.
$WarningPreference = 'SilentlyContinue'
$InformationPreference = 'SilentlyContinue'

# Modules are vendored into the repository; see runner.py for why.
if ($ModulePath -and (Test-Path $ModulePath)) {
    $env:PSModulePath = $ModulePath + [IO.Path]::PathSeparator + $env:PSModulePath
}

$result = [ordered]@{
    collected_at            = (Get-Date).ToUniversalTime().ToString('o')
    organization            = $Organization

    # Information protection
    labels                  = @()
    label_policies          = @()
    auto_label_policies     = @()

    # Data loss prevention
    dlp_policies            = @()
    dlp_rules               = @()

    # Data lifecycle / records management
    retention_policies      = @()
    retention_labels        = @()
    retention_label_policies = @()

    # Insider risk and communications
    information_barriers    = @()
    ib_segments             = @()
    communication_policies  = @()
    insider_risk_policies   = @()

    # Forensics and discovery
    audit_config            = $null
    audit_retention_policies = @()
    ediscovery_cases        = @()
    compliance_searches     = @()
    alert_policies          = @()

    # Coverage notes for areas with no cmdlet surface at all
    unavailable             = @()
    errors                  = @()
}

function Add-Area {
    param([string]$Area, [scriptblock]$Action)
    try {
        & $Action
    }
    catch {
        $message = $_.Exception.Message
        # A cmdlet that does not exist is a capability gap, not a failure:
        # Insider Risk, Communication Compliance and audit retention are all
        # E5-gated, and reporting "error" for an unlicensed feature would be
        # wrong. Classifying it as unavailable keeps §13.6 honest — the area is
        # visibly not assessed, rather than assessed and found empty.
        if ($message -match 'is not recognized as a name of a cmdlet') {
            $result.unavailable += [ordered]@{
                area   = $Area
                reason = "Cmdlet not available in this tenant — typically an E5 licence or role the application does not hold."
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

    Connect-IPPSSession @connectArgs -WarningAction SilentlyContinue | Out-Null
}
catch {
    # Connection failure is fatal. Emit what we have and exit non-zero so the
    # Python side records this as unauthorised rather than as empty data.
    $result.errors += [ordered]@{ area = 'connect'; message = $_.Exception.Message }
    $result | ConvertTo-Json -Depth 6 -Compress
    exit 1
}

# ---------------------------------------------------------------------------
# Information protection — sensitivity labels
# ---------------------------------------------------------------------------
Add-Area 'labels' {
    $result.labels = @(
        Get-Label | Select-Object Name, DisplayName, Guid, Priority, Disabled,
                                  ContentType, ParentId, Tooltip,
                                  @{n = 'HasEncryption'; e = { $null -ne $_.EncryptionEnabled -and $_.EncryptionEnabled } },
                                  @{n = 'HasWatermark'; e = { $null -ne $_.ApplyContentMarkingHeaderEnabled -and $_.ApplyContentMarkingHeaderEnabled } },
                                  @{n = 'HasDoubleKeyEncryption'; e = { [bool]$_.EncryptionDoubleKeyEncryptionUrl } }
    )
}

Add-Area 'label_policies' {
    # Distinct from labels: a label that is never published reaches no user.
    $result.label_policies = @(
        Get-LabelPolicy | Select-Object Name, Guid, Enabled, Mode, Labels,
                                        ExchangeLocation, SharePointLocation,
                                        ModernGroupLocation, Settings
    )
}

Add-Area 'auto_label_policies' {
    $result.auto_label_policies = @(
        Get-AutoSensitivityLabelPolicy | Select-Object Name, Guid, Mode, Enabled,
                                                       ApplySensitivityLabel,
                                                       ExchangeLocation, SharePointLocation,
                                                       OneDriveLocation
    )
}

# ---------------------------------------------------------------------------
# Data loss prevention
# ---------------------------------------------------------------------------
Add-Area 'dlp_policies' {
    $result.dlp_policies = @(
        Get-DlpCompliancePolicy | Select-Object Name, Guid, Enabled, Mode, Priority,
                                                ExchangeLocation, SharePointLocation,
                                                OneDriveLocation, TeamsLocation,
                                                EndpointDlpLocation, Comment
    )
}

Add-Area 'dlp_rules' {
    # The policy says where; the rule says what is detected and what happens.
    # A policy with no blocking action is not preventing anything.
    $result.dlp_rules = @(
        Get-DlpComplianceRule | Select-Object Name, Guid, Disabled, Policy, Priority,
                                              BlockAccess, BlockAccessScope,
                                              NotifyUser, GenerateAlert,
                                              @{n = 'SensitiveTypes'; e = { ($_.ContentContainsSensitiveInformation | ForEach-Object { $_.Name }) -join '; ' } }
    )
}

# ---------------------------------------------------------------------------
# Data lifecycle and records management
# ---------------------------------------------------------------------------
Add-Area 'retention_policies' {
    $result.retention_policies = @(
        Get-RetentionCompliancePolicy | Select-Object Name, Guid, Enabled, Mode,
                                                      ExchangeLocation, SharePointLocation,
                                                      OneDriveLocation, TeamsChatLocation,
                                                      ModernGroupLocation, RestrictiveRetention
    )
}

Add-Area 'retention_labels' {
    $result.retention_labels = @(
        Get-ComplianceTag | Select-Object Name, Guid, RetentionDuration, RetentionAction,
                                          IsRecordLabel, RegulatoryRecord, HasRetentionAction,
                                          Notes
    )
}

Add-Area 'retention_label_policies' {
    $result.retention_label_policies = @(
        Get-RetentionComplianceRule | Select-Object Name, Guid, Policy,
                                                    RetentionDuration, RetentionComplianceAction
    )
}

# ---------------------------------------------------------------------------
# Information barriers
# ---------------------------------------------------------------------------
Add-Area 'information_barriers' {
    $result.information_barriers = @(
        Get-InformationBarrierPolicy | Select-Object Name, Guid, State,
                                                     AssignedSegment, SegmentsAllowed,
                                                     SegmentsBlocked
    )
}

Add-Area 'ib_segments' {
    $result.ib_segments = @(
        Get-OrganizationSegment | Select-Object Name, Guid, UserGroupFilter
    )
}

# ---------------------------------------------------------------------------
# Communication compliance and insider risk
# ---------------------------------------------------------------------------
Add-Area 'communication_policies' {
    $result.communication_policies = @(
        Get-SupervisoryReviewPolicyV2 | Select-Object Name, Guid, Enabled,
                                                      Reviewers, Comment
    )
}

Add-Area 'insider_risk_policies' {
    $result.insider_risk_policies = @(
        Get-InsiderRiskPolicy | Select-Object Name, Guid, Enabled, Mode, Comment
    )
}

# ---------------------------------------------------------------------------
# Forensic readiness
# ---------------------------------------------------------------------------
Add-Area 'audit_config' {
    # Whether unified audit logging is on at all. Everything downstream of an
    # incident depends on this having been true beforehand.
    $config = Get-AdminAuditLogConfig
    $result.audit_config = [ordered]@{
        UnifiedAuditLogIngestionEnabled = $config.UnifiedAuditLogIngestionEnabled
        AdminAuditLogEnabled            = $config.AdminAuditLogEnabled
        AdminAuditLogAgeLimit           = [string]$config.AdminAuditLogAgeLimit
    }
}

Add-Area 'audit_retention_policies' {
    $result.audit_retention_policies = @(
        Get-UnifiedAuditLogRetentionPolicy | Select-Object Name, Guid, RetentionDuration,
                                                           Priority, RecordTypes, Operations
    )
}

Add-Area 'ediscovery_cases' {
    $result.ediscovery_cases = @(
        Get-ComplianceCase | Select-Object Name, Guid, Status, CaseType, CreatedDateTime
    )
}

Add-Area 'alert_policies' {
    $result.alert_policies = @(
        Get-ProtectionAlert | Select-Object Name, Guid, Disabled, Severity, Category,
                                            ThreatType, NotifyUser, AggregationType
    )
}

# ---------------------------------------------------------------------------
# Areas with no app-only cmdlet surface
# ---------------------------------------------------------------------------
# Recorded explicitly rather than omitted: a missing section must read as "not
# collectable", never as "nothing configured" (BUILD_PLAN §13.6).
$result.unavailable += @(
    [ordered]@{
        area   = 'compliance_manager'
        reason = 'Compliance Manager score and improvement actions have no app-only cmdlet or Graph surface. Capture manually from the portal.'
    },
    [ordered]@{
        area   = 'dspm_for_ai'
        reason = 'DSPM for AI reporting is portal-only at present. Related signals are collected via Graph (Copilot entitlement, AI service regions).'
    },
    [ordered]@{
        area   = 'trainable_classifiers'
        reason = 'Custom trainable classifier inventory is not reliably exposed app-only.'
    }
)

try { Disconnect-ExchangeOnline -Confirm:$false -ErrorAction SilentlyContinue } catch { }

# The single JSON object the Python collector parses. Must be the only stdout output.
$result | ConvertTo-Json -Depth 8 -Compress
