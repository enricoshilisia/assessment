# CPS Assessment Runbook

Field procedure for running customer assessments manually, pending the `cps-assess` platform.

**Maintainer:** Enrico Shilisia
**Last updated:** 11 August 2026

---

## 0. Tool inventory

Not every assessment is a repo you clone. Know which is which before you start.

| Assessment | Tool | Install method | Auth model |
|---|---|---|---|
| M365 Copilot readiness | `microsoft/m365-copilot-automated-readiness-assessment` | **git clone** | Service principal (app registration) |
| Zero Trust | `ZeroTrustAssessment` | **PowerShell Gallery module** — no clone | Delegated, via Graph PowerShell |
| Azure governance / landing zone | Azure Governance Visualizer (AzGovViz) | **git clone** upstream repo + `Az.Accounts` | Delegated (`Connect-AzAccount`); no Entra perms needed for a member user |
| Digital sovereignty | None — CPS-authored | n/a | n/a, until `cps-assess` ships |

---

## 1. One-time machine setup

Do this once per laptop. Skip if already done.

### 1.1 Long path support — do this first, reboot after

Elevated PowerShell:

```powershell
New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" `
  -Name "LongPathsEnabled" -Value 1 -PropertyType DWORD -Force
```

**Reboot.** `msgraph-sdk` has paths over 260 characters and will fail without this. Shortening the
install directory does not help — the package's own folder names consume most of the budget.

Verify after reboot:

```powershell
(Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled).LongPathsEnabled
```

### 1.2 Core tooling

Elevated PowerShell:

```powershell
winget install Microsoft.PowerShell -e --accept-source-agreements --accept-package-agreements
winget install Python.Python.3.12 -e
winget install Git.Git -e
```

**Close and reopen the terminal** so PATH refreshes. Verify:

```powershell
$PSVersionTable.PSVersion    # must be 7.x
python --version
git --version
```

Notes:

- If `python` opens the Microsoft Store: Settings → Apps → Advanced app settings → App execution
  aliases → disable `python.exe` and `python3.exe`.
- Use **PowerShell 7**, never Windows PowerShell 5.1. The window title reads "PowerShell 7 (x64)".
  Windows PowerShell on some CPS machines has a broken `PSModulePath` and lacks `Install-Module`.
- Prefer Python 3.12. 3.13/3.14 generally work but are less tested against `msgraph-sdk`.

### 1.3 PowerShell modules

Elevated **PowerShell 7**, `AllUsers` scope:

```powershell
Install-Module Microsoft.Graph.Authentication -Scope AllUsers -Force -AllowClobber
Install-Module Microsoft.Graph.Applications -Scope AllUsers -Force -AllowClobber
Install-Module ExchangeOnlineManagement -Scope AllUsers -Force -AllowClobber
```

`AllUsers`, not `CurrentUser`: the Documents folder is redirected into OneDrive on CPS machines, and
module installs there either fail or leave files as Files-On-Demand placeholders that will not load.

Silence means success. Verify:

```powershell
Get-Module Microsoft.Graph.Authentication, Microsoft.Graph.Applications, ExchangeOnlineManagement `
  -ListAvailable | Select-Object Name, Version
```

Do **not** install the full `Microsoft.Graph` meta-module. It is ~40 modules, hundreds of megabytes,
and hits the same long-path problem. See §5.1 for a conflict this creates with Zero Trust.

---

## 2. Folder convention

**One folder per engagement. Never reuse.**

```
C:\Tools\
  ├─ assess-kenchic-hq\
  ├─ assess-kenchic-nakuru\
  ├─ assess-mstcdc\
  └─ azgovviz\                 # shared, no per-customer state
```

The Copilot tool holds tenant configuration in `params.py` and credentials in `.env`. Reusing a
folder means a stale `params.py` silently pointing at the previous customer's tenant. If the app
happens to have access there, **the run succeeds and produces a complete report against the wrong
environment** — with no error to warn you. A fresh clone per engagement removes the risk entirely.

---

## 3. M365 Copilot Readiness Assessment

### 3.1 Customer prerequisites — confirm before booking the session

- **Defender XDR activated.** If nobody has opened security.microsoft.com for that tenant, it must
  be activated manually first. This requires choosing a data residency region **which cannot be
  changed afterwards**, so it is their decision, not yours. Allow 15 minutes provisioning plus their
  approval time.
- **Admin roles**: Global Administrator (for setup), Security Reader, Compliance Administrator,
  Power Platform Administrator.
- **Firewall**: Python allowed on port 8400 for the auth callback.
- **Tenant ID or primary domain** confirmed in writing.

### 3.2 Clone and install

Normal, **non-elevated** PowerShell 7. Not `C:\Windows\System32` — that is where an elevated shell
starts, and the tool writes `.env` and `Reports\` into its own directory.

```powershell
mkdir C:\Tools -Force
cd C:\Tools
git clone https://github.com/microsoft/m365-copilot-automated-readiness-assessment.git assess-CUSTOMER
cd assess-CUSTOMER
pip install --no-cache-dir -r requirements.txt
```

Watch for `Successfully installed msgraph-sdk`. It stalls at roughly 43/44 for 2–5 minutes while
extracting — that is normal, not a hang. Antivirus scanning each file is usually the cause.

If it fails on a path length, §1.1 did not take effect. Reboot and retry.

Verify:

```powershell
python -c "import msgraph, azure.identity; print('ok')"
```

### 3.3 Create the service principal

**Non-elevated** PowerShell 7 — elevated sessions handle the browser handoff badly.

```powershell
.\setup-service-principal.ps1
```

Sign in as the customer's Global Administrator. If no browser appears, check the taskbar; it opens
behind the terminal.

### 3.4 Verify the tenant before running — mandatory

```powershell
Get-Content .env | Select-String "TENANT_ID"
Get-Content params.py | Select-String "TENANT_ID"
```

**These two must match.** `params.py` overrides `.env`, and a mismatch produces AADSTS700016 at best
and a wrong-tenant report at worst. If `params.py` carries a stale value:

```powershell
(Get-Content params.py) -replace 'OLD-GUID', 'NEW-GUID' | Set-Content params.py
```

Sanity-check the GUID against the customer, not just against `.env`.

### 3.5 Run

Start narrow. Fifteen seconds, and you learn whether auth works before committing to a full run:

```powershell
python main.py --services M365 Entra
```

Then the rest:

```powershell
python main.py
```

Or selectively — note the quotes on names containing spaces:

```powershell
python main.py --services Defender Purview "Power Platform" "Copilot Studio" A365
```

Purview often works better run directly, since the script establishes the session first:

```powershell
.\collect_purview_data.ps1
```

Output lands in `Reports\` as timestamped CSV and XLSX.

```powershell
explorer .\Reports
```

### 3.6 Known data quality issues

Verify before quoting in any client-facing document:

- SharePoint site count has been reported as 0, 10 and 200 within a single run. Check the SharePoint
  admin centre.
- Copilot service plans may report 0 assigned users despite active licences. Check assigned versus
  available seats in the M365 admin centre.
- Total user count includes service and disabled accounts; mailbox count will be lower.

---

## 4. Zero Trust Assessment

> **The platform now runs this natively.** `frameworks/zero-trust.yaml` covers all five ZTA
> pillars (Identity, Devices, Data, Security Operations, Network) in 113 controls, each citing
> the equivalent ZTA test ID, from the same collection run as Copilot readiness. Use Microsoft's
> module below only as a cross-check, or for a customer who wants Microsoft's own report.
>
> Before the first platform run against a tenant that consented earlier, the customer must
> **consent again**: the CPS app now also requests the Intune, Defender incident, Defender for
> Identity, SharePoint settings and report-settings read scopes. Add them to the app with
> `deploy/add-graph-permissions.ps1`, which prints the consent URL. All are read-only. Network
> and Defender for Cloud checks use the existing Reader at Tenant Root Group; Entra log export
> needs Global Reader (already required for Tier B); email checks use the Tier B certificate.

**This is not a repo. Do not clone anything.**

### 4.1 Install and run

PowerShell 7:

```powershell
Install-Module ZeroTrustAssessment -Scope CurrentUser
Connect-ZtAssessment
Invoke-ZtAssessment
```

Three commands. The report opens in your default browser when it completes, with Overview, Identity,
Devices, Network and Data tabs.

### 4.2 Auth model — different from the Copilot tool

No service principal, no `.env`, no app registration. It authenticates **delegated** through the
Microsoft Graph PowerShell application. The first connection in a tenant requires a Global
Administrator to consent to the requested permissions; subsequent runs need lesser roles.

It connects to Microsoft Graph, Azure, Exchange, SharePoint and Azure Information Protection, so
expect several sign-in prompts on `Connect-ZtAssessment`.

Because there is no per-tenant credential file, there is no wrong-tenant risk of the kind described
in §2 — but equally no record of which tenant you ran against. **Note it manually.**

### 4.3 Known issues

**Graph module conflicts — read this before running.** Conflicting Microsoft Graph PowerShell
versions are the most common failure. Because §1.3 installs `Microsoft.Graph.Authentication` and
`Microsoft.Graph.Applications` at `AllUsers` scope for the Copilot tool, a version clash on this
machine is plausible. If `Connect-ZtAssessment` throws assembly or type-load errors:

```powershell
Get-Module Microsoft.Graph* -ListAvailable | Select-Object Name, Version, ModuleBase
```

Multiple versions of the same module across `AllUsers` and `CurrentUser` paths is the signature.
Microsoft's documented fix is to uninstall all Microsoft Graph PowerShell modules and reinstall
cleanly — but note that doing so **breaks `setup-service-principal.ps1` for the Copilot tool** until
you reinstall those two modules.

If both assessments are needed for the same customer, run the Copilot assessment first, then clean
up and run Zero Trust. Trying to keep both working simultaneously on one machine is not worth the
time; consider separate machines or a VM if this recurs.

**Stale versions.** Uninstall old versions before upgrading:

```powershell
Uninstall-PSResource ZeroTrustAssessment -Force -AllVersions
```

Then restart PowerShell before reinstalling.

**DuckDB DLL error** on a fresh Windows install — a missing native dependency. Check the tool's
Microsoft Learn troubleshooting page; it is a known issue with a documented fix.

---

## 5. Azure Governance / Landing Zone (AzGovViz)

Used for Azure landing zone and governance assessments. Also the reference implementation for the
`cps-assess` Azure collectors.

**Note:** this is a community project by a Microsoft employee, not a Microsoft product. It is listed
as a tool in the Cloud Adoption Framework Govern discipline, but is provided as-is with no
warranties. Say so if a client asks.

### 5.1 Which repository

Use the **upstream** repo, not the Azure org mirror:

```powershell
mkdir C:\Tools\azgovviz -Force
cd C:\Tools\azgovviz
git clone https://github.com/JulianHayward/Azure-MG-Sub-Governance-Reporting.git .
```

The `Azure/Azure-Governance-Visualizer` mirror lags upstream by releases and carries open "New
Upstream GitHub Release Available" PRs. Take the source of truth.

### 5.2 Git long paths — separate from the registry setting

Before cloning or running, set this. It is **not** the same as the `LongPathsEnabled` registry key
in §1.1, and the tool's own JSON output directory will hit it:

```powershell
git config --system core.longpaths true
```

Otherwise you get `fatal: cannot create directory at 'output/JSON_...': Filename too long`.

### 5.3 Dependencies

- PowerShell 7 (minimum 7.0.3)
- `Az.Accounts` module
- `AzAPICall` module — the script prompts to install the required version on first console run

```powershell
Install-Module Az.Accounts -Scope AllUsers -Force
Connect-AzAccount
```

### 5.4 Permissions — lighter than I previously stated

**Mandatory in every scenario: the `Reader` role on the Management Group.** That is the whole Azure
requirement.

For a **console run as a member user of the tenant, no Entra ID permissions are required at all.**
This is much lighter than the Copilot tool and worth knowing when scoping.

Exceptions:

| Scenario | Additional requirement |
|---|---|
| Guest user account, hardened tenant | Entra role `Directory readers` |
| Service principal / managed identity | Graph app permissions: `User.Read.All`, `Group.Read.All`, `Application.Read.All` |
| PIM eligibility reporting | `PrivilegedAccess.Read.AzureResources`, or use `-NoPIMEligibility` |

**Reader at the tenant root Management Group** is still what you want for a full landing zone
assessment — Root Management Group Id equals the Tenant Id. Reader on a child MG only assesses that
subtree.

### 5.5 Run

```powershell
cd C:\Tools\azgovviz
.\pwsh\AzGovVizParallel.ps1 -ManagementGroupId <TenantId>
```

**Recommended flags for a customer engagement:**

```powershell
.\pwsh\AzGovVizParallel.ps1 `
  -ManagementGroupId <TenantId> `
  -ALZPolicyAssignmentsChecker `
  -DoAzureConsumption `
  -DoNotShowRoleAssignmentsUserData `
  -StatsOptOut `
  -DoTranscript
```

Why each:

- `-ALZPolicyAssignmentsChecker` — the landing zone conformance feature. Clones the ALZ library and
  reports missing policy and set assignments against ALZ management groups. This is the finding that
  makes the assessment worth selling.
- `-DoAzureConsumption` — enables the cost optimisation and cleanup output: orphaned and unused
  resources with quantified savings, plus stopped-but-not-deallocated VMs still generating compute
  charges. This is the section clients act on fastest.
- `-DoNotShowRoleAssignmentsUserData` — scrubs personally identifiable information from role
  assignments. Use it unless the client has specifically asked to see named individuals.
- `-StatsOptOut` — the script otherwise sends anonymised usage statistics to Application Insights.
  Opt out on customer engagements as a matter of course.
- `-DoTranscript` — logs console output, useful when something fails mid-run.

**If their MG structure deviates from ALZ defaults**, map it explicitly or the checker will not
align:

```powershell
-ALZManagementGroupsIds @{
  root           = '<Intermediary root MG Id>'
  platform       = '<Platform MG Id>'
  connectivity   = '<Connectivity MG Id>'
  identity       = '<Identity MG Id>'
  management     = '<Management MG Id>'
  landing_zones  = '<Landing zones MG Id>'
  corp           = '<Corp MG Id>'
  online         = '<Online MG Id>'
  sandbox        = '<Sandbox MG Id>'
  decommissioned = '<Decommissioned MG Id>'
}
```

Most customers rename the intermediate root to their company name, so expect to need this.

### 5.6 Large tenants

Roughly 500+ subscriptions, or any tenant where the HTML output becomes unusable:

```powershell
.\pwsh\AzGovVizParallel.ps1 -ManagementGroupId <TenantId> -LargeTenant
```

`-LargeTenant` sets `-PolicyAtScopeOnly`, `-RBACAtScopeOnly`, `-NoResourceProvidersAtAll` and
`-NoScopeInsights`. Additional levers if it is still too slow or too large:

- `-ThrottleLimit 10` — raise parallelism above the default of 5
- `-NoPolicyComplianceStates` — skips compliance queries; also the fix for `ResponseTooLarge` errors
- `-NoResources` — much faster, but loses diagnostics capability and resource type statistics
- `-HtmlTableRowsLimit` — default 20,000 rows; beyond that the HTML table is skipped and only CSV
  and JSON are produced

### 5.7 Two things to warn the customer about in advance

**Defender for Cloud will likely raise a security alert.** The volume of resource queries looks like
reconnaissance. Tell their security team the run is happening, with the window, before you start.
Getting flagged as suspicious activity mid-engagement is avoidable and looks bad.

**The output is genuinely sensitive.** It documents the entire governance configuration, every role
assignment, and the full management group hierarchy. Treat the output folder as client-confidential,
store it in the engagement folder on SharePoint, and do not email it around.

Also worth knowing: any member user with Reader at a management group can run this. If the tenant is
not hardened, so can a guest. That is itself a finding worth raising.

### 5.8 Output

CSV, HTML, Markdown and JSON. The JSON export documents management groups, subscriptions, RBAC and
policy definitions and assignments in full — useful as a configuration backup and for change
tracking between assessments. Re-running later produces a resource fluctuation report showing what
was added or removed since the previous run, which is exactly the reassessment diff CPS wants to
sell.

## 6. Digital Sovereignty

**No tool exists.** The reference implementation found (`pedrolastiko/Digital-Sovereignty-Assessment-Tool`)
is a browser-based questionnaire whose regulatory content covers Canada and the EU only — nothing for
African jurisdictions.

Until `cps-assess` Phase 8, sovereignty assessments are manual: use the Azure and M365 collection
output as evidence, and apply jurisdiction analysis by hand against the relevant national
instrument (Kenya DPA 2019, Uganda DPPA 2019, Tanzania PDPA 2022, and so on).

**Verify the current text of any regulation before citing it.** These change.

---

## 7. Post-engagement cleanup

Do this every time. It is a commitment made in the scoping email.

**Copilot tool** — delete the app registration from the customer tenant:

Entra admin centre → App registrations → "M365 Copilot Readiness Assessment Tool" → Delete.

The secret expires in 30 days regardless, but leaving registrations behind accumulates clutter in a
customer's tenant and looks careless on a later audit. Confirm deletion to the customer in writing.

**Zero Trust** — nothing to delete server-side. Optionally remove the module and its output folder.

**Locally** — archive `Reports\` to the engagement folder on SharePoint, then remove `.env`:

```powershell
Remove-Item .env -Force
```

---

## 8. Customer prerequisites by assessment

The three tools authenticate differently, and that changes what you must ask the customer for.

### 8.1 The critical difference: who signs in

| Assessment | Auth model | Does CPS need an identity in their tenant? |
|---|---|---|
| Copilot Readiness | App-only (service principal) | **No.** Their admin consents once; collection runs unattended |
| Zero Trust | Delegated (Graph PowerShell) | **Yes.** Runs as a signed-in user |
| AzGovViz | Delegated (`Connect-AzAccount`) | **Yes.** Runs as a signed-in user |

For the two delegated tools you have four options. Agree one during scoping:

1. **Guest account for the consultant** — customer invites your CPS account as a guest, assigns
   Reader at tenant root MG, plus `Directory readers` for AzGovViz if their tenant is hardened.
   Cleanest for repeat work.
2. **Customer-provided named account** — they issue a temporary account. Workable, but you are then
   holding their credential, which is worse for both parties.
3. **Screen share, their hands** — their admin runs the commands while you direct. Slow but often
   the fastest path through a security review.
4. **Service principal** (AzGovViz only) — app-only is supported with `User.Read.All`,
   `Group.Read.All`, `Application.Read.All`. Avoids the identity question entirely.

Option 1 or 4 for anything you will repeat. Option 3 for a first engagement with a nervous client.

### 8.2 The Azure elevation trap

**A Global Administrator has no Azure resource access by default.** This blocks more engagements
than any other single item, and customers routinely do not know it.

Before anyone can assign Reader at tenant root Management Group, someone must elevate:

Entra admin centre → Properties → **Access management for Azure resources → Yes**

That grants User Access Administrator at root scope, and only then can the Reader assignment be
made. It should be toggled back off afterwards.

Flag this explicitly in scoping. "Our Global Admin will do it" is not sufficient — they cannot,
until they elevate.

### 8.3 Per-assessment prerequisites

**Copilot Readiness**

- Global Administrator available for the setup script (one time, ~10 minutes)
- Roles for collection: Security Reader, Compliance Administrator, Power Platform Administrator
- **Defender XDR activated.** If nobody has opened security.microsoft.com for the tenant, activation
  is required first. It involves choosing a data residency region **which cannot be changed later** —
  their decision, not yours. Allow 15 minutes provisioning plus their approval cycle
- Firewall permits Python on port 8400 for the auth callback
- Admin available ~2 hours; several collectors prompt for interactive sign-in
- Post-engagement: CPS deletes the app registration and confirms in writing

**Zero Trust**

- Global Administrator for first-time consent to the Microsoft Graph PowerShell application
- Subsequent runs need lesser roles
- Connects to Graph, Azure, Exchange, SharePoint and Azure Information Protection — expect several
  sign-in prompts in one session
- A CPS identity in their tenant, or their admin at the keyboard (§8.1)
- Nothing to clean up afterwards; no app registration is created

**Azure Governance / Landing Zone**

- **Reader at tenant root Management Group.** Subscription-level Reader is not sufficient — it makes
  management groups invisible and there is no landing zone assessment at all, not a degraded one
- Elevation per §8.2 before that assignment can be made
- A CPS identity in their tenant, or a service principal (§8.1)
- If a guest account and the tenant is hardened: Entra role `Directory readers`
- For PIM eligibility reporting: `PrivilegedAccess.Read.AzureResources`, or run with
  `-NoPIMEligibility`
- **Their security team notified in advance.** Defender for Cloud commonly flags the query volume as
  suspicious activity
- Large estates take substantially longer; do not book a 200-subscription tenant into one hour

### 8.4 Scoping email — combined assessment

Adapt per engagement. Send before booking anything.

---

Dear [Name],

Thank you for confirming the scope. Below is what we will need in place before the assessment.

**What we are running**

[Microsoft 365 Copilot readiness / Zero Trust security posture / Azure landing zone and governance].
All are read-only. No configuration is changed in your environment at any point, and no business
data is extracted — only configuration metadata and aggregate counts.

**1. Administrative access**

A Global Administrator is needed once, at the start, to authorise the assessment tooling. For the
assessment itself we need read access through the following roles: Security Reader, Compliance
Administrator, and Power Platform Administrator.

For the Azure assessment we require the **Reader** role assigned at your **tenant root Management
Group**. Reader on individual subscriptions is not sufficient, as it does not expose the management
group hierarchy the assessment depends on.

Please note that a Global Administrator does not hold Azure resource permissions by default. To make
that Reader assignment, an administrator must first enable *Access management for Azure resources*
in the Entra admin centre under Properties. This can be switched off again once the assignment is
made.

**2. Access method**

Two of the three assessments run under a signed-in user rather than an application. Please advise
which you would prefer:

- a guest account in your tenant for our consultant, with the read-only roles above; or
- a screen-shared session in which your administrator runs the commands while we direct.

The Copilot readiness assessment does not require either, as it runs under an application
registration you authorise once and which we remove on completion.

**3. Microsoft Defender XDR**

If the Defender portal has not previously been opened for your tenant, Defender XDR must be
activated before we begin. Activation requires selecting a data residency region, which cannot be
changed afterwards, so this is a decision for your team. Provisioning takes approximately 15
minutes. Please confirm whether this has already been done.

**4. Notification to your security team**

The Azure governance assessment issues a high volume of read queries and Microsoft Defender for
Cloud may raise this as suspicious activity. Please inform your security operations team of the
scheduled window so the activity is expected.

**5. Session logistics**

Please allow approximately two hours with an administrator available, as several stages require
interactive sign-in. The assessment can be run remotely or on site.

**6. Network**

If outbound traffic is filtered, please allow access to graph.microsoft.com,
login.microsoftonline.com, management.azure.com, api.securitycenter.microsoft.com and the Power
Platform admin endpoints.

**On completion**

We will remove any application registration created for the assessment and confirm this to you in
writing. The assessment output documents your governance configuration in detail and will be treated
as confidential to your organisation.

Once the above is confirmed we will propose dates.

Kind regards,

Enrico Shilisia
Cloud Productivity Solutions Limited

---

## 9. Quick reference

```powershell
# --- One-time per machine ---
# (elevated) long paths, then REBOOT
New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" `
  -Name "LongPathsEnabled" -Value 1 -PropertyType DWORD -Force

winget install Microsoft.PowerShell -e
winget install Python.Python.3.12 -e
winget install Git.Git -e

Install-Module Microsoft.Graph.Authentication -Scope AllUsers -Force -AllowClobber
Install-Module Microsoft.Graph.Applications -Scope AllUsers -Force -AllowClobber
Install-Module ExchangeOnlineManagement -Scope AllUsers -Force -AllowClobber

# --- Copilot readiness, per customer ---
cd C:\Tools
git clone https://github.com/microsoft/m365-copilot-automated-readiness-assessment.git assess-CUSTOMER
cd assess-CUSTOMER
pip install --no-cache-dir -r requirements.txt
.\setup-service-principal.ps1
Get-Content .env | Select-String "TENANT_ID"      # MUST match params.py
Get-Content params.py | Select-String "TENANT_ID"
python main.py --services M365 Entra              # smoke test
python main.py                                    # full run

# --- Zero Trust, per customer ---
Install-Module ZeroTrustAssessment -Scope CurrentUser
Connect-ZtAssessment
Invoke-ZtAssessment

# --- Azure governance / landing zone, once per machine ---
git config --system core.longpaths true
Install-Module Az.Accounts -Scope AllUsers -Force
mkdir C:\Tools\azgovviz -Force; cd C:\Tools\azgovviz
git clone https://github.com/JulianHayward/Azure-MG-Sub-Governance-Reporting.git .

# --- Azure governance, per customer (needs Reader at tenant root MG) ---
Connect-AzAccount
.\pwsh\AzGovVizParallel.ps1 -ManagementGroupId <TenantId> `
  -ALZPolicyAssignmentsChecker -DoAzureConsumption `
  -DoNotShowRoleAssignmentsUserData -StatsOptOut -DoTranscript
```
