<#
.SYNOPSIS
    Collects per-mailbox statistics from Exchange Online and emits one JSON
    object to stdout.

.DESCRIPTION
    BUILD_PLAN §13.3. Connects, runs cmdlets, emits JSON, disconnects. No
    formatting, no scoring, no Excel — the workbook is built by openpyxl in
    apps/usage/exports.py, which needs no Excel installed and runs on the
    Linux worker.

    This covers the ground Graph cannot. getMailboxUsageDetail gives storage
    and quota, but litigation hold, retention policy, archive quota, forwarding
    and account state have no reports-API equivalent. Where the two overlap,
    apps/usage prefers Graph and records which source each field came from.

    Sizes are emitted as raw bytes. The cmdlets return them as display strings
    ("1.234 GB (1,325,400,064 bytes)"), and every consumer wants the number, so
    the parse happens once here rather than in each caller.

    Connect-ExchangeOnline, not Connect-IPPSSession: this reads the mail estate
    rather than the compliance surface.

.NOTES
    Anything on stdout other than the final JSON object breaks the caller's
    json.loads(). Diagnostics go to stderr via Write-Error.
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
    collected_at    = (Get-Date).ToUniversalTime().ToString('o')
    organization    = $Organization
    mailboxes       = @()
    transport_rules = @()
    mailbox_plans   = @()
    unavailable     = @()
    errors          = @()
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
                reason = "Cmdlet not available in this tenant — typically a licence or role the application does not hold."
            }
        }
        else {
            $result.errors += [ordered]@{ area = $Area; message = $message }
            Write-Error "[$Area] $message" -ErrorAction Continue
        }
    }
}

function ConvertTo-Bytes {
    <#
        Exchange size properties stringify as "1.234 GB (1,325,400,064 bytes)".
        Pull the parenthesised byte count; return $null when there is nothing to
        parse, so the caller can distinguish "no quota set" from "zero bytes" —
        conflating those turns an unlimited mailbox into one at 100% of nothing.
    #>
    param($Value)
    if ($null -eq $Value) { return $null }
    $text = $Value.ToString()
    if ($text -match 'Unlimited') { return $null }
    if ($text -match '\(([\d,]+) bytes\)') {
        return [int64]($Matches[1] -replace ',', '')
    }
    # Some builds return a plain numeric already.
    $parsed = 0L
    if ([int64]::TryParse(($text -replace ',', ''), [ref]$parsed)) { return $parsed }
    return $null
}

function ConvertTo-Iso {
    param($Value)
    if ($null -eq $Value -or $Value -eq '') { return $null }
    try { return ([datetime]$Value).ToUniversalTime().ToString('o') }
    catch { return $null }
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
# Mailboxes
# ---------------------------------------------------------------------------
Add-Area 'mailboxes' {
    $mailboxes = Get-Mailbox -ResultSize Unlimited `
        -RecipientTypeDetails UserMailbox, SharedMailbox, RoomMailbox, EquipmentMailbox

    $rows = foreach ($mbx in $mailboxes) {
        # SilentlyContinue: a mailbox created but never signed into has no
        # statistics object at all. That is a real state worth reporting, not
        # an error, and it must not abort the loop over the other 400.
        $stats = Get-MailboxStatistics -Identity $mbx.Identity -ErrorAction SilentlyContinue

        $archiveStats = $null
        if ($mbx.ArchiveStatus -eq 'Active') {
            $archiveStats = Get-MailboxStatistics -Identity $mbx.Identity -Archive -ErrorAction SilentlyContinue
        }

        [ordered]@{
            display_name              = $mbx.DisplayName
            upn                       = [string]$mbx.UserPrincipalName
            primary_smtp              = [string]$mbx.PrimarySmtpAddress
            mailbox_type              = [string]$mbx.RecipientTypeDetails
            department                = $mbx.Department
            office                    = $mbx.Office
            when_created              = ConvertTo-Iso $mbx.WhenCreated

            storage_used_bytes        = ConvertTo-Bytes $stats.TotalItemSize
            item_count                = if ($null -ne $stats) { [int64]$stats.ItemCount } else { $null }
            deleted_item_size_bytes   = ConvertTo-Bytes $stats.TotalDeletedItemSize
            deleted_item_count        = if ($null -ne $stats) { [int64]$stats.DeletedItemCount } else { $null }

            issue_warning_quota_bytes = ConvertTo-Bytes $mbx.IssueWarningQuota
            prohibit_send_quota_bytes = ConvertTo-Bytes $mbx.ProhibitSendQuota
            prohibit_send_receive_quota_bytes = ConvertTo-Bytes $mbx.ProhibitSendReceiveQuota

            archive_status            = [string]$mbx.ArchiveStatus
            archive_size_bytes        = ConvertTo-Bytes $archiveStats.TotalItemSize
            archive_item_count        = if ($null -ne $archiveStats) { [int64]$archiveStats.ItemCount } else { $null }
            archive_quota_bytes       = ConvertTo-Bytes $mbx.ArchiveQuota
            auto_expanding_archive    = [bool]$mbx.AutoExpandingArchiveEnabled

            # Reported for completeness, but the usage app prefers Graph's
            # last-activity date: background assistants and migrations touch
            # mailboxes and reset LastLogonTime, so a mailbox nobody has opened
            # in a year can still look recently active here.
            last_logon                = ConvertTo-Iso $stats.LastLogonTime
            last_user_action          = ConvertTo-Iso $stats.LastUserActionTime

            account_disabled          = [bool]$mbx.AccountDisabled
            hidden_from_gal           = [bool]$mbx.HiddenFromAddressListsEnabled
            litigation_hold           = [bool]$mbx.LitigationHoldEnabled
            litigation_hold_duration  = [string]$mbx.LitigationHoldDuration
            in_place_holds            = @($mbx.InPlaceHolds)
            retention_policy          = [string]$mbx.RetentionPolicy
            forwarding_address        = [string]$mbx.ForwardingAddress
            forwarding_smtp_address   = [string]$mbx.ForwardingSmtpAddress
            deliver_to_mailbox_and_forward = [bool]$mbx.DeliverToMailboxAndForward
            litigation_hold_owner     = [string]$mbx.LitigationHoldOwner
        }
    }
    $result.mailboxes = @($rows)
}

# ---------------------------------------------------------------------------
# Supporting context
# ---------------------------------------------------------------------------
Add-Area 'mailbox_plans' {
    $result.mailbox_plans = @(
        Get-MailboxPlan -ErrorAction Stop |
            Select-Object Name, DisplayName, IsDefault,
                          @{n = 'ProhibitSendReceiveQuota'; e = { [string]$_.ProhibitSendReceiveQuota } }
    )
}

Add-Area 'transport_rules' {
    # Forwarding rules are a licence-position concern as well as a security one:
    # a mailbox whose mail is redirected elsewhere may not need its own seat.
    $result.transport_rules = @(
        Get-TransportRule -ErrorAction Stop |
            Select-Object Name, State, Priority, Mode, Description
    )
}

# ---------------------------------------------------------------------------
# Emit
# ---------------------------------------------------------------------------
try { Disconnect-ExchangeOnline -Confirm:$false -ErrorAction SilentlyContinue | Out-Null } catch { }

$result | ConvertTo-Json -Depth 6 -Compress
