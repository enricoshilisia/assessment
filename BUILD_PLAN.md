# CPS Assessment Platform — BUILD_PLAN.md

**Working name:** `cps-assess`
**Owner:** Enrico Shilisia, Cloud Productivity Solutions Limited
**Status:** Draft v2.0 — API-driven, no questionnaires
**Target markets:** Kenya, Uganda, Tanzania, expanding across Sub-Saharan Africa

---

## 0. Purpose

A Django platform that CPS consultants use to run, score, report on and track customer assessments
across multiple frameworks — Microsoft 365 Copilot readiness, Azure landing zone and governance,
digital sovereignty, Zero Trust, data protection posture — **entirely by reading customer
environments through APIs.**

No questionnaires. No client portals. No forms sent to customers. The consultant connects to the
tenant, the platform collects, scores, and produces a branded report.

The platform must:

1. Support multiple named CPS users with distinct roles and permissions.
2. Collect evidence automatically from Microsoft 365, Entra, Azure, Defender, Purview, Power
   Platform and Cisco estates.
3. Apply country-specific regulatory overlays so the same technical fact produces the correct
   legal finding in Kenya, Uganda, Tanzania, Nigeria and beyond.
4. Generate branded Word and PDF deliverables from CPS-supplied templates, with AI-assisted
   narrative, exportable and shareable.
5. Present a portfolio dashboard revealing gaps across all customers and all frameworks —
   including gaps outside the scope of the assessment currently being worked on.

---

## 1. What "API-only" means, precisely

### 1.1 The collection principle

Every finding traces to an API response captured at a known timestamp against a known tenant. No
client self-reporting.

This is a stronger product than a questionnaire tool, and the reason is worth internalising:
**self-assessment measures belief; API collection measures reality.** A client will tell you their
data is resident in-country. The storage account's `sku.name` says `Standard_GRS`, meaning Azure is
asynchronously replicating it to the paired region. The API knows. The client does not.

### 1.2 The honest limit

Roughly 80% of a sovereignty assessment is API-observable. The rest lives in contracts and
corporate records. The platform models the gap explicitly rather than pretending otherwise.

**Fully API-observable**

| Domain | Evidence available |
|---|---|
| Data residency | Tenant `preferredDataLocation`, `countryLetterCode`, Azure resource regions per subscription, storage replication SKU (LRS/ZRS/GRS/RA-GRS), backup vault regions, SQL geo-replication targets |
| Jurisdictional exposure | Provider ownership per resource, cross-tenant access settings, B2B federation, guest account origin domains, external sharing policies |
| Identity sovereignty | Admin role assignments, sign-in log country of origin for privileged accounts, federated domains, break-glass configuration, MFA and Conditional Access posture |
| Encryption control | Customer-managed vs platform-managed keys, Key Vault location and access policies, Double Key Encryption, label encryption settings |
| Supply chain | OAuth application consents, publisher verification status, enterprise app inventory, Graph Connector endpoints |
| Cloud governance | Management group hierarchy, policy definitions and assignments, compliance state, RBAC across all scopes, resource locks, tagging conformance |
| Landing zone design | Structural MG fingerprint, ALZ policy set drift, connectivity topology, deployment provenance (Terraform / Bicep / portal) |
| Infrastructure | ExpressRoute vs public egress, VNet topology and regions, Meraki device inventory |
| AI governance | Copilot service plan assignment, Azure OpenAI deployment regions, AI Foundry project regions, Copilot Studio agents and knowledge sources |
| Operational autonomy | Proprietary service dependency inventory, export capability per workload, backup retention |

**Not API-observable — requires consultant entry**

| Fact | Why no API has it |
|---|---|
| Contractual exit rights and notice periods | Lives in the MSA, not the tenant |
| Signed DPA and sub-processor list | Contractual |
| Whether a DPIA was performed and by whom | Organisational record |
| Physical datacentre or on-premises facility location | Not exposed by any cloud API |
| Legal entity structure and data controller designation | Corporate registry |
| Staff security awareness training completion | Usually an unconnected LMS |
| Regulatory registration (e.g. ODPC registration in Kenya) | Registrar record |
| Insurance and liability position | Contractual |

These become **consultant assertions** — a short internal form the consultant fills during the
engagement, roughly 12 fields. Not a questionnaire, not sent to the customer, no portal. Each is
attributed to the consultant who entered it and appears in the report with a clear evidence-source
marker.

### 1.3 Evidence provenance is visible in the report

Every finding carries its source:

- **Verified** — read from an API, with endpoint and collection timestamp recorded
- **Stated** — entered by a named consultant, with date
- **Inferred** — derived by correlating multiple API facts, with the derivation shown

Most assessment reports do not make this distinction. It is exactly what a bank's internal audit
function or a government procurement reviewer will ask about.

---

## 2. Non-negotiable design decisions

### 2.1 Framework content is data, never code

Controls, scoring rules, collector bindings and regulatory citations live in the database and are
authored through the admin. Adding Nigeria, or a new framework, is a content operation — not a
deployment.

Frameworks are versioned. `Framework(slug, version)` is immutable once published. Assessments
record which version they ran against.

### 2.2 Collectors are plugins, scoring is content

A collector's only job is to fetch a fact and emit a structured payload. It knows nothing about
scoring, severity, or which framework needs it. Scoring rules read the payload by key.

Consequence: changing "MFA below 90% is High" to "below 95%" is a content edit. Adding a framework
that reuses existing collectors requires no Python at all.

### 2.3 The canonical control taxonomy is the backbone

**This is what enables the cross-customer gap dashboard.**

Each framework has its own controls in its own language. Separately, CPS maintains a
`CanonicalControl` taxonomy — a stable, framework-independent list of facts about an IT estate.

```
CanonicalControl: IAM-001  "Multi-factor authentication enforced for all users"
  ← Copilot Readiness / Identity / "MFA enrolment coverage"
  ← Sovereignty / Access Control / "Strong authentication on sovereign workloads"
  ← Zero Trust / Identity / "MFA on all identities"
```

Findings aggregate across frameworks and customers. Without this, the portfolio dashboard is a list
you cannot roll up.

Build the taxonomy from published bases so it is defensible: **CIS Controls v8** for technical
controls, **NIST CSF 2.0** functions for grouping, plus a CPS sovereignty extension for residency,
jurisdiction and exit-rights controls neither covers.

### 2.4 One collection, many frameworks

A single collection run gathers everything the platform knows how to read — not just what the
current framework needs. One `CollectionRun` produces `Evidence` for every canonical control the
collected data can answer.

This is the mechanism behind the out-of-scope gap requirement in §9c. Running a Copilot readiness
assessment also reads Conditional Access, which answers Zero Trust and sovereignty controls the
customer has never been assessed against. **Collect once, score many times.**

### 2.5 Delivered reports are immutable snapshots

An issued report captures rendered content, framework version, scoring and branding. A later
framework revision must never retroactively change a document already sent. Regenerating produces
a new version with its own reference.

### 2.6 Every automated score can be overridden, with a reason

Collectors will be wrong, and a control may be satisfied by a compensating control no API can see.
Consultants override any score; every override records who, when and why. Reports show adjusted
scores; the audit trail retains the machine original.

### 2.7 Client credentials are a liability, not an asset

See §13.

---

## 3. Stack

| Layer | Choice | Rationale |
|---|---|---|
| Framework | Django 5.1 LTS | Enrico's primary stack; admin gives framework authoring free |
| Language | Python 3.12 | Matches Microsoft Graph SDK requirements |
| Database | PostgreSQL 16 | JSONB for evidence payloads; strong aggregates for the dashboard |
| Task queue | Celery 5 + Redis | Collection runs take minutes and must not block requests |
| UI | Django templates + HTMX + Alpine.js | Internal console — server-rendered ships faster than a SPA |
| CSS | Tailwind CSS | Consistent with existing CPS work |
| Charts | ApexCharts | Dashboard visualisations, no build step |
| Graph client | `msgraph-sdk` + `azure-identity` | Same libraries as the Microsoft tool |
| Azure client | `azure-mgmt-resource`, `azure-mgmt-storage`, `azure-mgmt-keyvault` | ARM collection |
| Word generation | `docxtpl` | Template-driven — consumes the CPS-supplied .docx directly |
| PDF generation | LibreOffice headless | PDF is a conversion of the Word, guaranteeing they match |
| AI narrative | Azure AI Foundry (primary), Claude API (alternate) | Provider-agnostic, per §11 |
| Staff auth | Django auth + Entra ID SSO (OIDC) | CPS staff sign in with work accounts |
| Customer auth | One CPS multi-tenant Entra app, admin consent by link | No per-customer secret ever stored — see §13 |
| Compliance auth | Certificate-based app-only + PowerShell 7 sidecar | Exchange/Purview cmdlet surface has no Python SDK |
| Storage | Azure Blob Storage | Reports, evidence archives, templates |
| Secrets | Azure Key Vault | Encryption keys, AI credentials |
| Deployment | Docker Compose on Azure VM | See §14 |

**On the UI choice.** A Next.js frontend is the wrong call. This is an internal tool for a handful
of consultants, dominated by tables, run status and documents. Django templates plus HTMX ships in
a third of the time and is maintainable by one person.

**On Celery.** Unlike the shared-hosting projects, this needs a real VM with Redis. Collection runs
are long, hit rate-limited APIs, and need retry with backoff. Do not cron this.

---

## 4. Repository layout

```
cps-assess/
├── manage.py
├── pyproject.toml
├── docker-compose.yml
├── Dockerfile
├── .env.example
├── CLAUDE.md
├── BUILD_PLAN.md
│
├── config/
│   ├── settings/{base,dev,staging,production}.py
│   ├── urls.py
│   ├── celery.py
│   └── wsgi.py
│
├── apps/
│   ├── accounts/            # CPS users, roles, invitations
│   ├── customers/           # customers, contacts, tenants, subscriptions
│   ├── catalog/             # frameworks, pillars, controls, scoring rules
│   ├── taxonomy/            # canonical controls, cross-framework mappings
│   ├── jurisdictions/       # countries, regulations, requirement overlays
│   ├── engagements/         # engagement lifecycle, assessments
│   ├── connections/         # tenant credentials, consent, health checks
│   ├── collectors/          # the heart of the product
│   │   ├── base.py
│   │   ├── registry.py
│   │   ├── runner.py
│   │   ├── microsoft/
│   │   │   ├── graph_org.py
│   │   │   ├── licensing.py
│   │   │   ├── entra_identity.py
│   │   │   ├── entra_access.py
│   │   │   ├── defender.py
│   │   │   ├── purview.py
│   │   │   ├── copilot.py
│   │   │   ├── usage.py
│   │   │   └── power_platform.py
│   │   ├── azure/
│   │   │   ├── subscriptions.py
│   │   │   ├── resources.py
│   │   │   ├── storage.py
│   │   │   ├── keyvault.py
│   │   │   ├── management_groups.py
│   │   │   ├── policy.py
│   │   │   ├── rbac.py
│   │   │   ├── alz/
│   │   │   │   ├── library.py        # ALZ policy library fetch and cache
│   │   │   │   ├── detector.py       # four-stage pattern detection, §7.1
│   │   │   │   └── reference.py      # canonical MG shapes, paired regions
│   │   │   ├── security.py
│   │   │   ├── networking.py
│   │   │   ├── backup.py
│   │   │   ├── operations.py
│   │   │   ├── cost.py
│   │   │   └── ai_services.py
│   │   ├── cisco/
│   │   │   ├── meraki.py
│   │   │   └── webex.py
│   │   └── powershell/           # Tier B sidecar scripts, §13.3
│   │       ├── runner.py         # subprocess wrapper, cert materialisation
│   │       ├── collect_purview.ps1
│   │       └── collect_exo.ps1
│   ├── evidence/            # evidence records, assertions, quality flags
│   ├── scoring/             # scoring engine, maturity models
│   ├── findings/            # normalised findings, latent findings, overrides
│   ├── reporting/           # templates, rendering, versioning, delivery
│   ├── ai/                  # narrative generation, provider abstraction
│   ├── analytics/           # portfolio dashboard, benchmarks, gap analysis
│   ├── notifications/       # email, share links
│   └── audit/               # append-only audit log
│
├── templates/
├── static/
├── media/{report_templates,customer_logos,generated}/
└── tests/
```

---

## 5. Domain model

### 5.1 accounts

```python
class Role(models.TextChoices):
    PLATFORM_ADMIN = "platform_admin", "Platform administrator"
    PRACTICE_LEAD  = "practice_lead",  "Practice lead"
    CONSULTANT     = "consultant",     "Consultant"
    ANALYST        = "analyst",        "Analyst"
    VIEWER         = "viewer",         "Viewer"

class User(AbstractUser):
    role            = CharField(choices=Role.choices, default=Role.CONSULTANT)
    job_title       = CharField(blank=True)
    phone           = CharField(blank=True)
    signature_block = TextField(blank=True)
    entra_object_id = CharField(blank=True, db_index=True)

class Invitation(models.Model):
    email       = EmailField()
    role        = CharField(choices=Role.choices)
    token       = CharField(unique=True)
    invited_by  = FK(User)
    expires_at  = DateTimeField()
    accepted_at = DateTimeField(null=True)
```

**Permission matrix**

| Capability | Admin | Lead | Consultant | Analyst | Viewer |
|---|:-:|:-:|:-:|:-:|:-:|
| Invite / deactivate users | ✔ | | | | |
| Author & publish frameworks | ✔ | ✔ | | | |
| Create customer / engagement | ✔ | ✔ | ✔ | | |
| Connect a tenant | ✔ | ✔ | ✔ | | |
| Manage stored credentials | ✔ | ✔ | | | |
| Run collection | ✔ | ✔ | ✔ | | |
| Enter consultant assertions | ✔ | ✔ | ✔ | ✔ | |
| Override a score | ✔ | ✔ | ✔ | | |
| Generate draft report | ✔ | ✔ | ✔ | | |
| **Approve & issue report** | ✔ | ✔ | | | |
| Share externally | ✔ | ✔ | | | |
| View portfolio dashboard | ✔ | ✔ | ✔ | ✔ | ✔ |
| Read audit log | ✔ | ✔ | | | |

Assignment is per-engagement as well as global: a consultant sees all customers on the portfolio
dashboard but edits only engagements they are assigned to.

### 5.2 customers

```python
class Customer(models.Model):
    name            = CharField(max_length=200)
    slug            = SlugField(unique=True)
    legal_name      = CharField(blank=True)
    country         = FK("jurisdictions.Country")
    industry        = FK("Industry")
    size_band       = CharField(choices=SIZE_BANDS)
    logo            = ImageField(upload_to="customer_logos/")
    primary_colour  = CharField(blank=True)
    account_manager = FK(User, null=True)
    is_group        = BooleanField(default=False)
    parent          = FK("self", null=True, related_name="branches")

class CustomerContact(models.Model):
    customer         = FK(Customer, related_name="contacts")
    full_name        = CharField()
    email            = EmailField()
    job_title        = CharField(blank=True)
    is_primary       = BooleanField(default=False)
    receives_reports = BooleanField(default=True)

class CustomerTenant(models.Model):
    customer       = FK(Customer, related_name="tenants")
    label          = CharField()          # "Head office", "Nakuru branch"
    tenant_id      = CharField()          # GUID
    primary_domain = CharField()
    is_default     = BooleanField(default=False)

class AzureSubscription(models.Model):
    tenant          = FK(CustomerTenant, related_name="subscriptions")
    subscription_id = CharField()
    display_name    = CharField()
    is_in_scope     = BooleanField(default=True)
```

The `parent` / `branches` relation directly addresses the Kenchic multi-branch case: branches roll
up to a group, and the dashboard presents either level.

### 5.3 connections — how the platform reaches a tenant

CPS registers **one** multi-tenant Entra application. Customers grant admin consent to it by link;
no per-customer app registration exists and no customer secret is ever stored. See §13 for the full
authentication model.

```python
class TenantConsent(models.Model):
    """Records that a customer granted admin consent to the CPS multi-tenant app."""
    tenant          = FK(CustomerTenant, related_name="consents")
    tenant_guid     = CharField()          # returned by the consent callback, must match
    consented_by    = CharField(blank=True)  # UPN of the granting admin, if returned
    consented_at    = DateTimeField()
    granted_scopes  = JSONField(default=list)
    requested_by    = FK(User)             # consultant who generated the link
    revoked_at      = DateTimeField(null=True)
    is_active       = BooleanField(default=True)

class ConsentRequest(models.Model):
    """A signed, single-use state token binding a consent link to an engagement."""
    engagement   = FK("engagements.Engagement", related_name="consent_requests")
    tenant       = FK(CustomerTenant)
    state_token  = CharField(unique=True, db_index=True)
    expires_at   = DateTimeField()
    used_at      = DateTimeField(null=True)
    created_by   = FK(User)

class DelegatedSession(models.Model):
    """Tier C only. Token lives in Redis; this row is metadata for audit."""
    tenant       = FK(CustomerTenant, related_name="delegated_sessions")
    service      = CharField()             # "power_platform"
    signed_in_as = CharField(blank=True)
    started_at   = DateTimeField(auto_now_add=True)
    expires_at   = DateTimeField()
    initiated_by = FK(User)

class ConnectionHealth(models.Model):
    tenant         = FK(CustomerTenant, related_name="health_checks")
    auth_tier      = CharField(choices=[("a","A — app-only, secret"),
                                        ("b","B — app-only, certificate"),
                                        ("c","C — delegated")])
    service        = CharField()          # "graph", "azure_arm", "exchange_compliance"
    is_reachable   = BooleanField()
    missing_scopes = JSONField(default=list)
    missing_roles  = JSONField(default=list)
    remediation    = TextField(blank=True)   # pre-filled command for the customer
    message        = TextField(blank=True)
    checked_at     = DateTimeField(auto_now_add=True)
```

Note what is absent: no `client_secret`, no per-tenant `client_id`, nothing encrypted per customer.
The only CPS-held secrets are the one app secret and the one certificate, both in Key Vault, both
shared across every customer. This removes the largest single risk in the v1 design.

**Pre-flight health check is a first-class feature.** Before any collection run the platform probes
all three auth tiers independently, reports exactly which scopes and roles are missing, and supplies
the customer-runnable command to fix each one. This turns the most common field problem —
discovering mid-session that the service principal lacks a directory role — into a check done days
before the meeting.

### 5.4 catalog — framework content

```python
class Framework(models.Model):
    slug          = SlugField()
    name          = CharField()
    version       = CharField()
    status        = CharField(choices=[("draft","Draft"),("published","Published"),
                                       ("retired","Retired")])
    description   = TextField()
    scoring_model = CharField(choices=SCORING_MODELS)
    published_at  = DateTimeField(null=True)
    published_by  = FK(User, null=True)

    class Meta:
        unique_together = [("slug", "version")]

class Pillar(models.Model):
    framework   = FK(Framework, related_name="pillars")
    code        = CharField()
    name        = CharField()
    description = TextField(blank=True)
    weight      = DecimalField(default=1.0)
    order       = PositiveIntegerField()

class Control(models.Model):
    pillar            = FK(Pillar, related_name="controls")
    code              = CharField()
    name              = CharField()
    intent            = TextField()
    canonical_control = FK("taxonomy.CanonicalControl", null=True)
    weight            = DecimalField(default=1.0)

    evidence_source   = CharField(choices=[("collector","API collector"),
                                           ("assertion","Consultant assertion"),
                                           ("derived","Derived from multiple collectors")])
    collector_key     = CharField(blank=True)     # "azure.storage_replication"
    payload_path      = CharField(blank=True)     # "cross_border_replicated"
    derivation        = TextField(blank=True)     # expression across collectors
    assertion_prompt  = TextField(blank=True)     # shown to consultant if source=assertion

    remediation       = TextField(blank=True)
    reference_url     = URLField(blank=True)
    order             = PositiveIntegerField()

class ScoringRule(models.Model):
    control      = FK(Control, related_name="scoring_rules")
    expression   = TextField()      # sandboxed expression over the payload
    score        = DecimalField()
    severity     = CharField(choices=SEVERITY_CHOICES)
    finding_text = TextField()      # "Only {coverage_pct}% of users enrolled in MFA"
    order        = PositiveIntegerField()
```

Rules evaluate in order; first match wins. `expression` runs in a **sandboxed restricted evaluator**
(`simpleeval` with a whitelist), never `eval()`. Framework authors are trusted staff, but the
sandbox stops an authoring mistake becoming remote code execution.

There is no `Question` model. Removed entirely.

### 5.5 taxonomy — the cross-framework backbone

```python
class CanonicalDomain(models.Model):
    code = CharField(unique=True)     # "IAM", "DATA", "SOV", "NET", "OPS", "AI"
    name = CharField()

class CanonicalControl(models.Model):
    domain            = FK(CanonicalDomain, related_name="controls")
    code              = CharField(unique=True)     # "SOV-004"
    name              = CharField()
    description       = TextField()
    cis_ref           = CharField(blank=True)
    nist_csf_ref      = CharField(blank=True)
    is_api_observable = BooleanField(default=True)     # §1.2

class ControlMapping(models.Model):
    canonical  = FK(CanonicalControl, related_name="mappings")
    control    = FK("catalog.Control", related_name="canonical_mappings")
    confidence = CharField(choices=[("exact","Exact"),("partial","Partial"),
                                    ("related","Related")])
    note       = TextField(blank=True)
```

Only `exact` and `partial` feed portfolio aggregation. `related` is kept for navigation but
excluded from roll-ups so the dashboard does not overstate comparability.

### 5.6 jurisdictions — the regulatory overlay

```python
class Country(models.Model):
    iso2         = CharField(max_length=2, unique=True)
    name         = CharField()
    region       = CharField()
    is_supported = BooleanField(default=False)

class Regulation(models.Model):
    country        = FK(Country, related_name="regulations")
    short_name     = CharField()
    full_title     = CharField()
    regulator      = CharField(blank=True)
    citation_url   = URLField(blank=True)
    domain         = CharField(choices=[("data_protection","Data protection"),
                                        ("cyber","Cybersecurity"),
                                        ("sector","Sector-specific"),
                                        ("ai","AI governance"),
                                        ("cloud","Cloud / localisation")])
    effective_date = DateField(null=True)
    superseded_by  = FK("self", null=True)
    last_verified  = DateField(null=True)
    verified_by    = FK(User, null=True)
    summary        = TextField()

class JurisdictionRequirement(models.Model):
    canonical         = FK("taxonomy.CanonicalControl", related_name="jurisdiction_reqs")
    country           = FK(Country)
    regulation        = FK(Regulation, null=True)
    obligation        = TextField()
    citation          = CharField(blank=True)
    weight_multiplier = DecimalField(default=1.0)
    is_mandatory      = BooleanField(default=False)
```

**Content maintenance is a product commitment, not a one-time load.** `last_verified` and
`superseded_by` exist because these instruments change. Build the quarterly review into the
operating rhythm (§15). A sovereignty report citing a repealed provision destroys credibility with
exactly the government and financial-sector buyers this targets.

Seed for launch:

| Country | Primary instruments to model |
|---|---|
| Kenya | Data Protection Act 2019 and Regulations; Computer Misuse and Cybercrimes Act 2018; CBK guidance for regulated institutions |
| Uganda | Data Protection and Privacy Act 2019 and Regulations 2021 |
| Tanzania | Personal Data Protection Act 2022 and Regulations |
| Rwanda | Law 058/2021 on protection of personal data and privacy |
| Nigeria | Nigeria Data Protection Act 2023 |
| Ghana | Data Protection Act 2012 (Act 843) |
| South Africa | POPIA |
| Continental | AU Malabo Convention |

Verify every entry against the current official text before publication. Do not seed from memory or
secondary summaries.

### 5.7 engagements

```python
class Engagement(models.Model):
    customer     = FK(Customer, related_name="engagements")
    reference    = CharField(unique=True)          # "CPS-2026-0142"
    title        = CharField()
    country      = FK("jurisdictions.Country")     # drives the overlay
    status       = CharField(choices=[("draft","Draft"),("connecting","Connecting"),
                                      ("collecting","Collecting"),("analysis","Analysis"),
                                      ("review","Internal review"),("delivered","Delivered"),
                                      ("archived","Archived")])
    lead         = FK(User, related_name="led_engagements")
    team         = M2M(User, related_name="engagements")
    started_on   = DateField(null=True)
    delivered_on = DateField(null=True)

class Assessment(models.Model):
    """One framework applied within one engagement."""
    engagement     = FK(Engagement, related_name="assessments")
    framework      = FK("catalog.Framework")       # pinned version
    tenant         = FK("customers.CustomerTenant")
    status         = CharField(choices=ASSESSMENT_STATUS)
    scope_pillars  = M2M("catalog.Pillar", blank=True)   # empty = all
    collection_run = FK("collectors.CollectionRun", null=True)
    started_at     = DateTimeField(null=True)
    completed_at   = DateTimeField(null=True)
    overall_score  = DecimalField(null=True)
    maturity_level = CharField(blank=True)
```

Selecting "Copilot Readiness + Digital Sovereignty" creates two `Assessment` rows sharing one
engagement, one tenant, one country overlay — and, critically, **one collection run** (§2.4).

### 5.8 collectors

```python
class CollectionRun(models.Model):
    tenant       = FK("customers.CustomerTenant", related_name="runs")
    consent      = FK("connections.TenantConsent")
    triggered_by = FK(User)
    status       = CharField(choices=[("queued","Queued"),("running","Running"),
                                      ("partial","Partial success"),("complete","Complete"),
                                      ("failed","Failed")])
    started_at   = DateTimeField(null=True)
    finished_at  = DateTimeField(null=True)
    scope        = JSONField(default=dict)     # collector groups requested
    summary      = JSONField(default=dict)     # counts per service

class CollectorResult(models.Model):
    run           = FK(CollectionRun, related_name="results")
    collector_key = CharField(db_index=True)
    service       = CharField()
    status        = CharField(choices=[("ok","OK"),("skipped","Skipped"),
                                       ("unauthorised","Unauthorised"),
                                       ("throttled","Throttled"),("error","Error")])
    payload       = JSONField(null=True)
    raw_response  = JSONField(null=True)       # purged per retention policy
    error_detail  = TextField(blank=True)
    duration_ms   = PositiveIntegerField(null=True)
    collected_at  = DateTimeField(auto_now_add=True)

class DataQualityFlag(models.Model):
    run         = FK(CollectionRun, related_name="quality_flags")
    description = TextField()
    values      = JSONField()       # the conflicting values and their sources
    severity    = CharField(choices=[("info","Info"),("warning","Warning")])
    resolved_by = FK(User, null=True)
    resolution  = TextField(blank=True)
```

`DataQualityFlag` handles the "0 / 10 / 200 SharePoint sites" problem directly. When two endpoints
disagree, the platform raises a flag rather than silently choosing. The report surfaces these in a
verification annex. This is a feature, not an apology — it is what separates a credible assessment
from a generated one.

### 5.9 evidence and findings

```python
class Evidence(models.Model):
    tenant            = FK("customers.CustomerTenant")
    canonical_control = FK("taxonomy.CanonicalControl", null=True, db_index=True)
    control           = FK("catalog.Control", null=True)
    source            = CharField(choices=[("collector","API collector"),
                                           ("assertion","Consultant assertion"),
                                           ("derived","Derived")])
    collector_result  = FK(CollectorResult, null=True)
    payload           = JSONField()
    stated_by         = FK(User, null=True)      # for assertions
    collected_at      = DateTimeField()
    is_current        = BooleanField(default=True)   # supersession, never delete

class Finding(models.Model):
    assessment        = FK(Assessment, related_name="findings")
    control           = FK("catalog.Control")
    canonical_control = FK("taxonomy.CanonicalControl", null=True, db_index=True)
    evidence          = FK(Evidence, null=True)

    machine_score     = DecimalField(null=True)
    machine_severity  = CharField(blank=True)
    final_score       = DecimalField(null=True)
    final_severity    = CharField(choices=SEVERITY_CHOICES)

    provenance        = CharField(choices=[("verified","Verified"),
                                           ("stated","Stated"),
                                           ("inferred","Inferred")])   # §1.3

    title             = CharField()
    observation       = TextField()
    recommendation    = TextField()
    jurisdiction_note = TextField(blank=True)
    priority          = CharField(choices=PRIORITY_CHOICES)
    effort            = CharField(choices=[("quick","Quick win"),("project","Project"),
                                           ("commercial","Commercial decision")])
    phase             = PositiveSmallIntegerField(null=True)
    is_blocking       = BooleanField(default=False)
    ai_narrative      = TextField(blank=True)
    ai_reviewed_by    = FK(User, null=True)

class LatentFinding(models.Model):
    """A gap observed from collected data but outside any current assessment scope. §9c"""
    tenant            = FK("customers.CustomerTenant", related_name="latent_findings")
    canonical_control = FK("taxonomy.CanonicalControl", db_index=True)
    evidence          = FK(Evidence)
    severity          = CharField(choices=SEVERITY_CHOICES)
    observation       = TextField()
    detected_at       = DateTimeField(auto_now_add=True)
    promoted_to       = FK(Finding, null=True)   # if later brought into scope
    dismissed_by      = FK(User, null=True)
    dismissal_reason  = TextField(blank=True)

class ScoreOverride(models.Model):
    finding       = FK(Finding, related_name="overrides")
    old_score     = DecimalField(null=True)
    new_score     = DecimalField()
    old_severity  = CharField(blank=True)
    new_severity  = CharField()
    reason        = TextField()          # mandatory
    overridden_by = FK(User)
    created_at    = DateTimeField(auto_now_add=True)
```

`canonical_control` is denormalised onto `Finding` and `Evidence` deliberately. The dashboard
queries it constantly; joining through `Control → ControlMapping` on every load is the first thing
that would fall over at scale.

### 5.10 reporting

```python
class ReportTemplate(models.Model):
    name            = CharField()
    kind            = CharField(choices=[("assessment","Single assessment"),
                                         ("combined","Combined engagement"),
                                         ("executive","Executive summary"),
                                         ("portfolio","Portfolio review")])
    docx_file       = FileField(upload_to="report_templates/")
    placeholder_map = JSONField(default=dict)
    is_default      = BooleanField(default=False)
    uploaded_by     = FK(User)
    version         = PositiveIntegerField(default=1)

class Report(models.Model):
    engagement   = FK(Engagement, related_name="reports")
    assessments  = M2M(Assessment)
    template     = FK(ReportTemplate)
    reference    = CharField(unique=True)      # "CPS-2026-0142-R2"
    version      = PositiveIntegerField(default=1)
    status       = CharField(choices=[("generating","Generating"),("draft","Draft"),
                                      ("in_review","In review"),("approved","Approved"),
                                      ("issued","Issued"),("superseded","Superseded")])
    snapshot     = JSONField()
    docx_file    = FileField(null=True)
    pdf_file     = FileField(null=True)
    generated_by = FK(User, related_name="generated_reports")
    approved_by  = FK(User, null=True, related_name="approved_reports")
    issued_at    = DateTimeField(null=True)

class ReportShare(models.Model):
    report          = FK(Report, related_name="shares")
    token           = CharField(unique=True, db_index=True)
    recipient_email = EmailField()
    expires_at      = DateTimeField()
    password_hash   = CharField(blank=True)
    max_downloads   = PositiveSmallIntegerField(null=True)
    download_count  = PositiveSmallIntegerField(default=0)
    revoked_at      = DateTimeField(null=True)
    created_by      = FK(User)

class ShareAccessLog(models.Model):
    share      = FK(ReportShare, related_name="accesses")
    ip_address = GenericIPAddressField()
    user_agent = TextField()
    action     = CharField(choices=[("view","Viewed"),("download","Downloaded")])
    at         = DateTimeField(auto_now_add=True)
```

---

## 6. Collector catalogue

This is the heart of the product. Each entry is a collector to build, the API it reads, and the
canonical controls it answers.

### 6.1 Microsoft Graph — organisation and licensing

| Key | Reads | Answers |
|---|---|---|
| `graph.organization` | `/organization` — country code, preferred data location, tenant type | Data residency, jurisdiction |
| `graph.subscribed_skus` | `/subscribedSkus` — SKUs, service plans, consumed units | Licensing, Copilot entitlement, retired workload detection |
| `graph.service_plan_assignment` | Per-user service plan state | Copilot seat assignment vs purchase |
| `graph.domains` | `/domains` — verified, federated, default | Federation exposure, identity sovereignty |
| `graph.directory_roles` | `/directoryRoles` + members | Privileged access, admin count |

### 6.2 Entra — identity and access

| Key | Reads | Answers |
|---|---|---|
| `entra.mfa_coverage` | `/reports/authenticationMethods/userRegistrationDetails` | MFA enrolment percentage |
| `entra.auth_methods` | Authentication method policies | Passwordless, phishing-resistant adoption |
| `entra.conditional_access` | `/identity/conditionalAccess/policies` | CA posture, app-targeted policies, gaps |
| `entra.legacy_auth` | Sign-in logs filtered to legacy protocols | Legacy authentication exposure |
| `entra.privileged_signin_geo` | Sign-in logs for privileged roles, by country | **Admin location sovereignty** |
| `entra.guest_accounts` | `/users?$filter=userType eq 'Guest'` grouped by domain | External access exposure |
| `entra.cross_tenant_access` | `/policies/crossTenantAccessPolicy` | Inbound/outbound tenant trust |
| `entra.named_locations` | Named location policies | Geographic access control |
| `entra.group_licensing` | Group-based licence assignments | Licensing governance |
| `entra.pim` | PIM eligible vs permanent assignments | Standing privilege |

`entra.privileged_signin_geo` deserves attention. It answers "where are your administrators
physically located when they hold your keys?" — a core sovereignty question no questionnaire
answers honestly, and one the sign-in logs answer definitively.

### 6.3 Azure Resource Manager — residency and data

| Key | Reads | Answers |
|---|---|---|
| `azure.subscriptions` | `/subscriptions` | Estate scope |
| `azure.resource_regions` | All resources grouped by `location` | **Data residency, per resource** |
| `azure.storage_replication` | Storage `sku.name` (LRS/ZRS/GRS/RA-GRS) | **Cross-border geo-replication** |
| `azure.storage_encryption` | Encryption settings, CMK vs PMK, public blob access | Encryption key control |
| `azure.keyvault` | Vault locations, key types, HSM backing, purge protection, access model | Key sovereignty |
| `azure.sql_geo_replication` | Failover groups and secondary regions | Cross-border replication |
| `azure.backup_vaults` | Recovery Services vault regions, redundancy | Backup residency |
| `azure.ai_services` | Azure OpenAI / AI Foundry deployment regions and models | **AI inference location** |

`azure.storage_replication` is the single highest-value sovereignty collector. A `Standard_GRS`
account silently replicates to its paired region — a fact almost no customer knows and no
self-assessment ever surfaces.

### 6.3b Azure governance and landing zone conformance

**This is a sellable framework in its own right — see §8b.**

| Key | Reads | Answers |
|---|---|---|
| `azure.management_groups` | `/providers/Microsoft.Management/managementGroups` — full tree | **Landing zone structural fingerprint** |
| `azure.mg_subscription_placement` | Subscription-to-MG assignment | Estate organisation, orphaned subscriptions |
| `azure.policy_definitions` | Custom definitions, orphaned definitions, initiative composition | Policy authoring maturity |
| `azure.policy_assignments` | Assignments by scope, exemptions, enforcement mode | Governance coverage |
| `azure.policy_compliance` | Compliance state per assignment | Whether policy is actually enforced or merely present |
| `azure.alz_conformance` | Assigned policy set diffed against the published ALZ library | **ALZ version, drift, missing assignments** |
| `azure.rbac_assignments` | Role assignments across MG, subscription, RG and resource scopes | Access sprawl |
| `azure.rbac_custom_roles` | Custom role definitions, orphaned definitions, write-permission roles | Privilege design |
| `azure.classic_admins` | Classic co-administrators still present | Legacy privilege |
| `azure.resource_locks` | Lock coverage on subscriptions, RGs, critical resources | Change control |
| `azure.tagging_conformance` | Tag presence and naming against CAF standard | Operational hygiene |
| `azure.deployment_provenance` | MG-scope deployment history, resource tags, module signatures | **How ALZ was deployed: Terraform, Bicep, or portal** |

`azure.deployment_provenance` matters more than it looks. A Terraform-managed estate must be
remediated through the pipeline, not the portal — advice that ignores this is worse than no advice,
because portal changes get reverted on the next apply and the client loses trust in the report.

### 6.3c Azure security posture

| Key | Reads | Answers |
|---|---|---|
| `azure.defender_cloud` | Defender for Cloud plans, secure score, recommendations | Cloud security posture |
| `azure.public_exposure` | Public IPs, public endpoints, exposed management ports | Attack surface |
| `azure.nsg_rules` | NSG rules permitting `0.0.0.0/0`, any-any rules | Network exposure |
| `azure.private_endpoints` | Private endpoint vs service endpoint vs public adoption | Data path exposure |
| `azure.disk_encryption` | Unencrypted disks, encryption-at-host, CMK coverage | Encryption coverage |
| `azure.identity_workload` | Managed identity vs service principal with secret | Credential hygiene |

### 6.3d Azure network, resilience and operations

| Key | Reads | Answers |
|---|---|---|
| `azure.network_topology` | VNets, peerings, Azure Firewall, vWAN hubs, gateways | **Hub-spoke vs Virtual WAN vs flat** |
| `azure.connectivity` | ExpressRoute, VPN, forced tunnelling, egress paths | Network path sovereignty |
| `azure.dns_architecture` | Private DNS zones, resolver configuration, zone linking | Name resolution design |
| `azure.backup_coverage` | Protected vs unprotected workloads, retention | Resilience gaps |
| `azure.availability_zones` | Zone usage per workload | Resilience design |
| `azure.diagnostic_settings` | Diagnostic setting coverage, destinations | Observability coverage |
| `azure.log_analytics` | Workspace inventory, sprawl, retention, region | Central logging maturity |
| `azure.alert_coverage` | Alert rules, action groups, orphaned alerts | Operational readiness |
| `azure.cost_waste` | Unattached disks, idle public IPs, deallocated VMs, oversized SKUs | Cost optimisation |
| `azure.commitment_coverage` | Reservation and savings plan coverage vs eligible spend | Commercial optimisation |

Include `azure.cost_waste` even though it is not a security or sovereignty control. It produces
the findings clients act on fastest, and a report that identifies more annual waste than the
assessment cost effectively pays for itself in the first meeting.

### 6.4 Defender

| Key | Reads | Answers |
|---|---|---|
| `defender.xdr_entitlement` | Licence presence for XDR | Detection capability |
| `defender.device_onboarding` | Onboarded device count and OS mix | Endpoint coverage |
| `defender.oauth_apps` | Cloud App Security OAuth app inventory and risk | **Third-party data access exposure** |
| `defender.incidents` | Open incidents by severity | Live risk posture |
| `defender.o365_protection` | Defender for Office plan and policy state | Email protection |
| `defender.secure_score` | Microsoft Secure Score and controls | Benchmarkable posture metric |

### 6.5 Purview

| Key | Reads | Answers |
|---|---|---|
| `purview.sensitivity_labels` | Label inventory | Classification scheme exists |
| `purview.label_policies` | **Published** label policies | Whether labels actually reach users |
| `purview.dlp_policies` | DLP policy inventory, scope, actions | Data loss prevention coverage |
| `purview.retention` | Retention policies and labels | Retention governance |
| `purview.information_barriers` | IB segments and policies | Internal segregation |
| `purview.audit_retention` | Audit log retention configuration | Forensic readiness |
| `purview.dke` | Double Key Encryption configuration | **Customer-held key sovereignty** |

The labels-vs-policies distinction matters: Kenchic had seven labels and zero policies. Two
separate collectors, one derived finding.

### 6.6 Copilot and AI

| Key | Reads | Answers |
|---|---|---|
| `copilot.service_plans` | Copilot service plan provisioning and assignment | Entitlement vs deployment |
| `copilot.graph_connectors` | Connector inventory and status | External grounding coverage |
| `copilot.studio_agents` | Copilot Studio agent inventory and knowledge sources | Agent governance |
| `copilot.usage` | Copilot usage reports where available | Adoption measurement |
| `copilot.data_location` | Copilot processing and storage location | AI residency |

### 6.7 Usage and content

| Key | Reads | Answers |
|---|---|---|
| `usage.sharepoint` | Site count, file count, activity rate | Content grounding foundation |
| `usage.teams` | Active users, meeting volume | Collaboration baseline |
| `usage.exchange` | Active mailboxes, mail flow | Communication baseline |
| `usage.onedrive` | Accounts, storage, activity | Personal content estate |

### 6.8 Power Platform

| Key | Reads | Answers |
|---|---|---|
| `power.environments` | Environment inventory and **regions** | Low-code data residency |
| `power.dlp_policies` | Connector DLP boundaries | Low-code data governance |
| `power.connectors` | Custom and third-party connectors in use | Shadow integration exposure |

### 6.9 Cisco (Phase 12)

| Key | Reads | Answers |
|---|---|---|
| `meraki.devices` | Device inventory, firmware, location | Infrastructure inventory |
| `meraki.network_config` | VLANs, firewall rules, VPN | Network posture |
| `webex.compliance` | Recording retention and location | Communication residency |

### 6.10 Consultant assertions (the non-API 20%)

A short internal form, roughly 12 fields, never sent to the customer:

- Contractual exit rights and notice period
- DPA signed with each major processor (yes/no + date)
- Sub-processor list obtained (yes/no)
- DPIA performed for Copilot deployment (yes/no + date)
- Data protection registration with the national regulator (e.g. ODPC Kenya)
- Named Data Protection Officer
- On-premises facility locations
- Legal entity and data controller designation
- Cyber insurance in place
- Incident response plan tested (yes/no + last test)
- Staff security awareness training completion rate
- Business continuity plan covering cloud provider withdrawal

Each renders in the report marked **Stated**, attributed to the consultant, with the date.

---

## 7. Collector interface

```python
class BaseCollector(ABC):
    key: str                        # "azure.storage_replication"
    service: str                    # "azure_arm"
    display_name: str
    auth_tier: str                  # "a" secret | "b" certificate | "c" delegated, §13.2
    required_scopes: list[str]
    required_roles: list[str]
    answers: list[str]              # canonical control codes, e.g. ["SOV-004", "DATA-011"]
    is_optional: bool = False       # run continues if this one fails

    @abstractmethod
    def authenticate(self, consent: TenantConsent) -> Any: ...

    @abstractmethod
    def collect(self, client: Any, tenant: CustomerTenant) -> dict: ...

    def health_check(self, client: Any) -> ConnectionHealth: ...

    def emit(self, run: CollectionRun, payload: dict) -> CollectorResult: ...
```

Example:

```python
@register_collector
class StorageReplicationCollector(BaseCollector):
    key = "azure.storage_replication"
    service = "azure_arm"
    display_name = "Storage account geo-replication"
    auth_tier = "a"
    required_roles = ["Reader"]
    answers = ["SOV-004", "SOV-007", "DATA-011"]

    def collect(self, client, tenant):
        accounts, geo, cross_border = [], [], []
        for sub in tenant.subscriptions.filter(is_in_scope=True):
            for acct in client.storage_accounts.list(sub.subscription_id):
                entry = {
                    "name": acct.name,
                    "location": acct.location,
                    "sku": acct.sku.name,
                    "is_geo": acct.sku.name in GEO_REPLICATED_SKUS,
                    "paired_region": PAIRED_REGIONS.get(acct.location),
                }
                accounts.append(entry)
                if entry["is_geo"]:
                    geo.append(entry)
                    if crosses_border(acct.location, entry["paired_region"]):
                        cross_border.append(entry)
        return {
            "total_accounts": len(accounts),
            "geo_replicated": len(geo),
            "cross_border_replicated": len(cross_border),
            "cross_border_detail": cross_border,
            "accounts": accounts,
        }
```

The scoring rule reads `cross_border_replicated` from the payload. Collector and scoring stay
decoupled: changing the severity threshold is a content edit, not a deployment.

**Runner behaviour**

- Collectors run concurrently within a service, sequentially across services
- Graph throttling (429 + `Retry-After`) handled with proper backoff
- A failed collector marks `CollectorResult.status` and the run continues — never abort everything
  because Purview lacked a role
- **Tier degradation**: if an auth tier is unavailable, its collectors are marked `skipped` with
  the reason, and the report states which sections were not assessed. Never a silent gap
- Every result timestamped and attributed to the run
- Raw responses retained per the configured window, then purged

### 7.1 Landing zone detection logic

Azure Landing Zone leaves a structural fingerprint that is hard to produce by accident. Detection
runs in four stages, each raising or lowering confidence rather than returning a binary verdict.

**Stage 1 — Management group topology.** ALZ prescribes a specific tree: an intermediate root
beneath Tenant Root, then Platform (containing Management, Connectivity and Identity), Landing
Zones (containing Corp and Online), Sandbox and Decommissioned. `azure.management_groups` returns
the whole tree in one traversal. Score the match structurally — depth, branching, child naming —
not by exact string equality, because most customers rename the intermediate root to their own
company name.

AzGovViz confirms this design: its ALZ checker exposes an `-ALZManagementGroupsIds` parameter
precisely so the operator can map a deviating structure onto the ALZ archetype. Our detector should
**infer that mapping** from topology rather than requiring it as input, and fall back to asking the
consultant to confirm the mapping when confidence is low. That inference is a genuine improvement
over the reference tool.

**Stage 2 — Policy set diff.** Compare assigned policy and initiative definitions against the
published ALZ library. This yields the strongest signal available: whether it is ALZ, approximately
which version, which assignments are missing, and how far the estate has drifted since deployment.

**Stage 3 — Connectivity variant.** Determine hub-spoke versus Virtual WAN versus neither, from
peering patterns, Azure Firewall presence and vWAN hub resources. ALZ supports both topologies;
identifying which one narrows remediation advice considerably.

**Stage 4 — Deployment provenance.** MG-scope deployment history, resource tags and module
signatures distinguish the Terraform (`caf-enterprise-scale`), Bicep (`ALZ-Bicep`) and portal
accelerator paths.

**Output** is a `LandingZonePattern` record:

```python
class LandingZonePattern(models.Model):
    run              = FK(CollectionRun, related_name="lz_patterns")
    pattern          = CharField(choices=[("alz","Azure Landing Zone"),
                                          ("alz_partial","ALZ-derived, significant drift"),
                                          ("custom_structured","Custom, structured"),
                                          ("flat","Flat / no management group design"),
                                          ("unknown","Indeterminate")])
    confidence       = DecimalField()             # 0-1, from the four stages
    detected_version = CharField(blank=True)
    topology         = CharField(blank=True)      # "hub_spoke", "vwan", "flat"
    deployment_method= CharField(blank=True)      # "terraform", "bicep", "portal", "unknown"
    mg_depth         = PositiveSmallIntegerField(null=True)
    drift_summary    = JSONField(default=dict)    # missing / extra / modified assignments
    evidence         = JSONField(default=dict)    # per-stage scores and reasoning
```

**Critical scoring principle: "not ALZ" is not "bad."** Many well-run estates use a partner's own
reference architecture, or a deliberately simpler design appropriate to their size. The framework
assesses **conformance to the pattern detected**, not conformance to Microsoft's template. Grading a
sound custom estate as non-compliant because it does not match ALZ is a credibility failure — and a
particularly costly one if the partner who designed it is in the room.

Where the pattern is `flat` or `unknown` and the estate is large enough to warrant structure, that
is itself a legitimate high-severity finding — but it is a finding about the absence of governance
design, not about the absence of ALZ specifically.

### 7.2 Reference implementation

**Read the Azure Governance Visualizer (AzGovViz) source before writing any Azure governance
collector.** It is an open-source PowerShell tool, referenced in Microsoft's own Cloud Adoption
Framework and landing zone architecture guidance, that traverses the management group hierarchy
down to subscription level and captures policy, RBAC, security and Entra insights. It includes an
ALZ policy assignment checker that clones the ALZ library and diffs it against the tenant —
precisely the Stage 2 mechanism above.

Port its approach, particularly:

- ARM traversal and batching by management group level
- Throttling and `ResponseTooLarge` handling on large tenants
- Orphaned policy and role definition detection
- Role assignment resolution through Entra group membership

This is field-hardened logic representing years of production use against large tenants. Do not
rediscover it.

**What `cps-assess` adds over AzGovViz** — this is the product argument, worth being clear about:

| AzGovViz | cps-assess |
|---|---|
| One tenant, one run, static HTML | Multi-customer portfolio with history |
| Governance data | Scored findings with severity and priority |
| No deliverable | Branded Word and PDF from the CPS template |
| Azure only | Findings normalised alongside M365 in one taxonomy |
| No legal context | Jurisdiction overlay per country |
| No human layer | Score override, roadmap phasing, consultant judgment |
| Point-in-time | Reassessment diff over time |

---

## 8. Scoring engine

| Model | Use | Output |
|---|---|---|
| `weighted_percentage` | Technical assessments | 0–100 per control, weighted roll-up |
| `maturity_5` | Sovereignty, governance | Level 1–5, mode/mean roll-up |
| `pass_fail_blocking` | Compliance gates | Pass/fail, blocking failure fails the pillar |
| `composite` | Hybrid frameworks | Different models per pillar |

Roll-up: control → pillar (weighted mean) → assessment (weighted mean of pillars). Blocking
failures propagate: a failed blocking control caps its pillar at "Not ready" regardless of other
scores. This mirrors how the Microsoft tool declares NOT READY on two critical gaps while most
checks pass — an honest posture verdict, not an average.

**Derived controls** evaluate expressions across several collector payloads:

```
purview.sensitivity_labels.count > 0 AND purview.label_policies.count == 0
  → "Labels authored but never published"

azure.storage_replication.cross_border_replicated > 0
  AND graph.organization.country_code == "KE"
  → "Personal data replicating outside Kenya"
```

**Jurisdiction application:**

```python
def apply_jurisdiction(finding, country):
    req = JurisdictionRequirement.objects.filter(
        canonical=finding.canonical_control, country=country
    ).first()
    if not req:
        return finding
    if req.is_mandatory and finding.final_score < PASS_THRESHOLD:
        finding.final_severity = escalate(finding.final_severity)
        finding.is_blocking = True
    finding.final_score *= req.weight_multiplier
    finding.jurisdiction_note = render_obligation(req)
    return finding
```

---

## 9. Phase plan

Each phase is independently shippable and ends with something demonstrable.

---

### Phase 0 — Foundations (Week 1)

**Deliverable:** deployable application with users and roles working.

- [ ] Repository, `pyproject.toml`, pinned dependencies
- [ ] Django project with split settings
- [ ] PostgreSQL, Redis, Celery wired and proven with a trivial task
- [ ] **Second Celery queue and PowerShell sidecar container** — PowerShell 7 plus
      `ExchangeOnlineManagement` in the worker image, per §13.3. Retrofitting this later means
      reworking the Compose file, the Dockerfile and the queue routing at once
- [ ] Azure Key Vault integration for the app secret and Tier B certificate
- [ ] Docker Compose for local development
- [ ] Custom `User` model with `Role` — **first migration**, painful later
- [ ] Entra ID SSO via `mozilla-django-oidc`, local password fallback for break-glass
- [ ] Invitation flow
- [ ] Base layout, navigation, Tailwind pipeline
- [ ] `audit` app with append-only `AuditEvent` and `record()` helper
- [ ] `pytest` + `factory_boy` + coverage baseline
- [ ] GitHub Actions: `ruff`, format check, test, build

**Exit:** Enrico invites Peter Mwakughu, he signs in with his CPS account, lands on an empty
dashboard, sign-in appears in the audit log.

---

### Phase 1 — Customers, frameworks, taxonomy (Weeks 2–3)

**Deliverable:** frameworks authored in the admin, customers on record.

- [ ] `customers` app: Customer, CustomerContact, CustomerTenant, AzureSubscription, Industry
- [ ] Customer CRUD, logo upload with validation and resizing
- [ ] Parent/branch relationship with group roll-up
- [ ] `catalog` app: Framework, Pillar, Control, ScoringRule
- [ ] Framework versioning: publish clones to a new version; published versions read-only
- [ ] Nested admin for pillars → controls → scoring rules
- [ ] Framework import/export as YAML — reviewable in git, portable between environments
- [ ] `taxonomy` app: CanonicalDomain, CanonicalControl, ControlMapping
- [ ] Seed taxonomy from CIS v8 + NIST CSF 2.0 + CPS sovereignty extension
- [ ] Mapping UI and unmapped-control coverage report

**Exit:** a stripped-down Copilot Readiness framework (3 pillars, 12 controls) is published and
every control maps to a canonical control.

---

### Phase 2 — Tenant consent and collector framework (Weeks 4–5)

**Deliverable:** a customer can grant access by clicking a link, and the platform can prove exactly
what it can reach.

- [ ] Register the **CPS multi-tenant Entra application**; document the full read-only scope list
- [ ] Generate and upload the Tier B certificate; store the private key in Key Vault
- [ ] `connections` app: TenantConsent, ConsentRequest, DelegatedSession, ConnectionHealth
- [ ] **Consent link generation** with signed, single-use, expiring `ConsentRequest` state token
- [ ] **Consent callback handler** — validate state, validate the returned `tenant` matches the
      engagement's tenant GUID, record consent, mark the request used
- [ ] Post-consent page: pre-filled Azure Reader and Global Reader commands per §13.5
- [ ] Scoping email template containing the link, both commands, and the full permission list
- [ ] Tier A auth: client credentials against the customer tenant
- [ ] Tier B auth: certificate-based app-only, certificate materialised per run and deleted
- [ ] Tier C auth: device code flow, token in Redis with TTL, `DelegatedSession` audit row
- [ ] **Three-tier pre-flight health check** with per-tier status and pre-filled remediation
- [ ] Azure RBAC verification: confirm Reader is present at Tenant Root Group scope
- [ ] `collectors` app: BaseCollector with `auth_tier`, registry, runner
- [ ] `CollectionRun`, `CollectorResult`, `DataQualityFlag` models
- [ ] Celery orchestration with concurrency, retry, backoff, throttle handling
- [ ] Live run progress UI (HTMX polling): per-collector status, errors surfaced not swallowed
- [ ] Two proof collectors: `graph.organization` (Tier A), one PowerShell sidecar collector (Tier B)

**Exit:** send a consent link to a test tenant, have an admin click it and run the two commands,
then see all three tiers report green on the health check and two collectors return payloads.

---

### Phase 3 — Microsoft 365 collector suite (Weeks 6–9)

**Deliverable:** full M365 collection across all three auth tiers.

- [ ] **Confirm the current Graph surface for Purview** before writing any sidecar script — build
      PowerShell collectors only for what Graph genuinely does not cover (§13.3)
- [ ] All of §6.1 Graph organisation and licensing (Tier A)
- [ ] All of §6.2 Entra identity and access (Tier A)
- [ ] All of §6.4 Defender (Tier A)
- [ ] All of §6.5 Purview (Tier B where Graph is insufficient)
- [ ] All of §6.6 Copilot and AI (Tier A)
- [ ] All of §6.7 usage and content (Tier A)
- [ ] §6.8 Power Platform — attempt Tier A, fall back to Tier C device code
- [ ] PowerShell sidecar scripts: connect, run cmdlets, emit JSON, disconnect. No logic
- [ ] Sidecar hardening: hard timeout, orphaned session cleanup, stderr capture
- [ ] `DataQualityFlag` emission on conflicting values
- [ ] Raw payload retention policy and purge task
- [ ] Collector regression tests against recorded fixtures (`vcrpy` cassettes)

**Exit:** a collection run against the CPS tenant populates evidence for every canonical control the
M365 estate can answer, with Tier B collectors degrading cleanly when the directory role is absent.

---

### Phase 4 — Scoring, findings and consultant assertions (Weeks 10–11)

**Deliverable:** collected evidence becomes scored findings.

- [ ] `scoring` app with sandboxed rule evaluator (`simpleeval`, whitelisted)
- [ ] Four scoring models per §8
- [ ] Derived-control expression evaluation across collector payloads
- [ ] Control → pillar → assessment roll-up honouring weights and blocking flags
- [ ] Jurisdiction overlay application
- [ ] Finding generation with templated observation and recommendation
- [ ] `provenance` set correctly: verified / stated / inferred
- [ ] **Consultant assertion form** — the §6.10 fields, internal only
- [ ] `ScoreOverride` with mandatory reason and full audit
- [ ] Findings review screen: filter by pillar, severity, provenance; inline override
- [ ] Roadmap phase assignment
- [ ] Idempotent recalculation task

**Exit:** a Kenya engagement shows higher severity on a data-residency control than an identical
engagement in a country without a localisation requirement.

---

### Phase 5 — Report generation (Weeks 12–13) — **MVP boundary**

**Deliverable:** branded Word and PDF from the CPS-supplied template.

- [ ] `ReportTemplate` upload and management
- [ ] Template placeholder contract per §10
- [ ] Upload validation: parse, list variables found, warn on unknown, error on missing required
- [ ] Customer logo injection via `InlineImage` at the template anchor
- [ ] CPS logo in header — template-driven, never hardcoded
- [ ] Report builder: choose template, select assessments, toggle sections
- [ ] Chart rendering to PNG (matplotlib, headless) for embedding
- [ ] Word generation via `docxtpl`
- [ ] PDF via LibreOffice headless conversion of the generated Word
- [ ] **Evidence provenance annex** — every finding's source and collection timestamp
- [ ] **Data quality annex** — unresolved `DataQualityFlag` entries
- [ ] Snapshot capture per §2.5
- [ ] Version history with finding-count diff between versions
- [ ] Review and approval workflow: Consultant → Practice Lead → Issued
- [ ] Download in both formats

**Exit:** upload the CPS template, generate a Kenchic report, and Word and PDF are consistent with
correct logos, customer name and consultant signature.

---

### Phase 6 — Azure deep assessment and landing zone (Weeks 14–17)

**Deliverable:** the second sellable framework — Azure Landing Zone and Governance Assessment —
plus the sovereignty evidence base.

Four weeks rather than two, because this is not a supporting collector suite. It is a product.

**6a — Estate and residency (Week 14)**

- [ ] `azure.subscriptions`, `azure.resource_regions`
- [ ] `azure.storage_replication` including paired-region and cross-border logic
- [ ] `azure.storage_encryption`, `azure.keyvault`
- [ ] `azure.sql_geo_replication`, `azure.backup_vaults`, `azure.ai_services`
- [ ] Paired-region reference table with cross-border determination per country
- [ ] Multi-subscription handling with in-scope selection
- [ ] **Scale handling**: batching by management group level, throttle backoff, resumable runs

**6b — Governance and landing zone detection (Week 15)**

- [ ] `azure.management_groups` with full tree traversal
- [ ] `azure.mg_subscription_placement`, orphaned subscription detection
- [ ] `azure.policy_definitions`, `azure.policy_assignments`, `azure.policy_compliance`
- [ ] `azure.alz_conformance` — clone and diff against the published ALZ library
- [ ] `azure.rbac_assignments`, `azure.rbac_custom_roles`, `azure.classic_admins`
- [ ] `azure.resource_locks`, `azure.tagging_conformance`
- [ ] `azure.deployment_provenance`
- [ ] **`LandingZonePattern` detection engine** per §7.1, four-stage with confidence scoring
- [ ] Management group hierarchy visualisation for the report

**6c — Security, network and operations (Week 16)**

- [ ] `azure.defender_cloud`, `azure.public_exposure`, `azure.nsg_rules`
- [ ] `azure.private_endpoints`, `azure.disk_encryption`, `azure.identity_workload`
- [ ] `azure.network_topology`, `azure.connectivity`, `azure.dns_architecture`
- [ ] `azure.backup_coverage`, `azure.availability_zones`
- [ ] `azure.diagnostic_settings`, `azure.log_analytics`, `azure.alert_coverage`
- [ ] `azure.cost_waste`, `azure.commitment_coverage`

**6d — Framework authoring and report (Week 17)**

- [ ] Author the **CPS Azure Landing Zone and Governance Assessment** framework — seven pillars:
  1. **Landing zone conformance** — pattern detected, drift from that pattern, structural design
  2. **Policy and governance** — coverage, enforcement, exemption hygiene, orphaned definitions
  3. **Identity and RBAC** — direct assignments, classic admins, custom role sprawl, standing privilege
  4. **Security posture** — Defender coverage, public exposure, encryption, network rules
  5. **Network architecture** — topology conformance, private connectivity, DNS design
  6. **Resilience and operations** — backup coverage, zone usage, observability, alerting
  7. **Cost and commercial** — waste, commitment coverage, SKU rightsizing
- [ ] Map every control to canonical controls
- [ ] Pattern-relative scoring per §7.1 — conformance to the detected pattern, not to ALZ by default
- [ ] Azure-specific report template with MG hierarchy diagram and residency map
- [ ] Cost annex with annualised waste figure

**Exit:** run against a customer Azure estate and produce a report that correctly identifies the
landing zone pattern, its deployment method, drift from the published ALZ policy set, and a
quantified annual cost-waste figure.

---

### Phase 7 — AI narrative layer (Week 18)

**Deliverable:** reports read like a consultant wrote them.

- [ ] `ai` app with provider-agnostic interface:
  ```python
  class NarrativeProvider(ABC):
      def generate(self, prompt: str, context: dict, max_tokens: int) -> str: ...
  ```
- [ ] `AzureAIFoundryProvider` (primary), `AnthropicProvider` (alternate), `NullProvider` (tests)
- [ ] Provider selection by environment variable, no code change to switch
- [ ] Prompt templates as versioned database records, editable by Practice Leads
- [ ] Generation targets: executive summary, per-finding narrative, roadmap prose, jurisdiction
      commentary, conclusion
- [ ] **Grounding contract:** the prompt receives only structured finding data; the system prompt
      forbids introducing facts
- [ ] **Numbers injected by template substitution after generation, never generated.** A
      post-generation check flags any number in the output absent from the input context
- [ ] **Mandatory human review** — a report cannot reach `approved` with unreviewed AI blocks
- [ ] Regeneration with consultant steer
- [ ] Token usage and cost logging per engagement
- [ ] Graceful degradation: provider down → template narrative, report still generates

**Exit:** generate the Kenchic executive summary, a consultant edits two paragraphs, and the report
cannot be approved until every AI block is marked reviewed.

---

### Phase 8 — Digital sovereignty framework (Weeks 19–21)

**Deliverable:** the sovereignty product, live, for three countries.

- [ ] Author the CPS Digital Sovereignty Framework — six pillars:
  1. **Data residency and localisation** — where data lives, replication, transfer mechanisms
  2. **Jurisdictional exposure** — foreign legal reach, provider ownership, disclosure risk
  3. **Identity and access sovereignty** — who holds the keys, admin location, break-glass
  4. **Infrastructure and supply chain** — hosting regions, connectivity, third-party access
  5. **Operational autonomy and exit** — lock-in, portability, continuity on vendor withdrawal
  6. **AI and data governance** — inference location, training data, AI regulation alignment
- [ ] Bind every control to a collector key or mark it an assertion
- [ ] Map all controls to canonical controls; author new sovereignty canonical entries
- [ ] `jurisdictions` content: Kenya, Uganda, Tanzania at launch
- [ ] `JurisdictionRequirement` rows linking canonical controls to statutory obligations
- [ ] Sovereignty report template with jurisdiction annex
- [ ] Power Platform collectors (§6.8) — environment regions matter here
- [ ] **Vendor-neutrality review** — see §16

**Exit:** run the sovereignty assessment for a Kenyan and a Tanzanian customer with identical
technical estates, and confirm the reports differ correctly in their legal findings.

---

### Phase 9 — Portfolio dashboard and cross-customer gaps (Weeks 22–24)

**Deliverable:** the requirement that makes this a platform rather than a report generator.

**9a — CPS overview**

- [ ] Customers assessed, engagements by status, assessments completed this quarter
- [ ] Framework coverage matrix: customers × frameworks
- [ ] Recent activity feed, consultant workload, reports awaiting approval
- [ ] **Connection health board** — tenants with expiring credentials or failing collectors

**9b — Cross-customer gap analysis**

Powered entirely by `Finding.canonical_control`.

- [ ] **Gap prevalence table** — share of assessed customers failing each canonical control,
      filterable by country, industry, size band
- [ ] **Heat map** — canonical domains × customers, coloured by severity
- [ ] **Customer risk ranking** — weighted open critical and high findings
- [ ] **Trend view** — prevalence over time as reassessments accumulate
- [ ] **Benchmark card** — "39% MFA coverage; peer median for Kenyan manufacturing, 250–1000 staff,
      is 61%" — minimum sample size of five, `n` always displayed
- [ ] **Opportunity view** — customers with an open critical finding matching a CPS service line

**9c — Out-of-scope gap surfacing**

The specific requirement: while working one engagement, reveal gaps outside the current report.

- [ ] **Latent finding detection** — because collection is framework-agnostic (§2.4), every run
      produces evidence for canonical controls no current assessment covers. Score them anyway and
      write `LatentFinding` rows.
- [ ] `LatentFinding` explicitly excluded from all report generation
- [ ] **Adjacent findings panel** on every engagement — findings and latent findings for this
      customer from other assessments and prior engagements, grouped by canonical domain
- [ ] **Cross-sell prompt** — "This customer shows 4 unassessed critical gaps in Data Protection.
      Propose an assessment?" generating a draft scope
- [ ] Dismissal with reason, so noise clears permanently
- [ ] Customer 360: every engagement, assessment, finding and latent finding, full history

**Exit:** open Kenchic, and see sovereignty and data-protection gaps discovered by the Copilot
collection run, clearly marked out of scope for the current report, with one click to propose that
work.

---

### Phase 10 — Delivery and sharing (Week 25)

- [ ] Email delivery to customer contacts from a CPS-branded template
- [ ] Secure share links: expiring, optionally password-protected, download-capped
- [ ] Share access log — who opened it, when, from where
- [ ] Revocation
- [ ] Remediation tracking: mark findings resolved, capture closure evidence
- [ ] **Reassessment diff** — re-run collection and show what changed since the last report. This
      is where API-only collection pays off dramatically: a genuine machine-verified before/after
- [ ] Internal notifications: report awaiting approval, collector failed, credential expiring
- [ ] Scheduled reassessment reminders

---

### Phase 11 — Hardening and deployment (Weeks 26–27)

- [ ] Security review against OWASP ASVS L2
- [ ] Credential handling audit per §13
- [ ] Rate limiting on share endpoints
- [ ] CSP, HSTS, secure cookies, `SECURE_SSL_REDIRECT`
- [ ] Field-level encryption verified for all credential storage
- [ ] Backup and restore tested end to end — restore into staging, prove a report regenerates
- [ ] Disaster recovery runbook
- [ ] Load test dashboard aggregates against 100 customers and 50,000 findings
- [ ] Sentry, structured logging, health endpoints
- [ ] Staging environment matching production
- [ ] Deployment runbook and rollback procedure

---

### Phase 12 — Beyond v1

- Cisco collectors: Meraki, Webex, Catalyst
- Google Workspace and AWS collectors
- On-premises Active Directory collector
- Additional frameworks: Zero Trust, CIS benchmark, ISO 27001 readiness, PCI DSS scoping
- Additional countries across West and Southern Africa
- Anonymised industry benchmark reports as published CPS thought leadership
- **Continuous monitoring mode** — scheduled collection with drift alerting. The natural endpoint
  of an API-only design: assessment stops being an event and becomes a subscription
- White-label mode for partner resale
- Odoo integration: engagement → project, report issued → invoice

---

## 10. Report template contract

The CPS-supplied `.docx` is a `docxtpl` template. Publish this contract to whoever authors it.

### Engagement and customer

```
{{ customer.name }}              {{ customer.legal_name }}
{{ customer.country }}           {{ customer.industry }}
{{ engagement.reference }}       {{ engagement.title }}
{{ report.reference }}           {{ report.version }}
{{ report.issued_date }}         {{ report.classification }}
{{ consultant.full_name }}       {{ consultant.job_title }}
{{ approver.full_name }}
```

### Logos

```
{{ customer_logo }}     InlineImage, sized by the template
{{ cps_logo }}          InlineImage, normally in the header
```

Place `{{ customer_logo }}` inside a table cell or paragraph sized as desired. The platform never
repositions — the template is authoritative.

### Scores

```
{{ overall_score }}              {{ overall_maturity }}
{% for a in assessments %}{{ a.framework_name }} {{ a.score }} {{ a.verdict }}{% endfor %}
{% for p in pillars %}{{ p.name }} {{ p.score }} {{ p.verdict }} {{ p.finding_count }}{% endfor %}
```

### Findings

```
{% for f in findings_critical %}
  {{ f.title }} {{ f.observation }} {{ f.recommendation }}
  {{ f.jurisdiction_note }} {{ f.priority }} {{ f.effort }} {{ f.provenance }}
{% endfor %}
```

Also: `findings_high`, `findings_medium`, `findings_low`, `findings_all`, `findings_by_pillar`,
`blocking_findings`.

### Roadmap

```
{% for phase in roadmap %}
  {{ phase.number }} {{ phase.label }} {{ phase.timeframe }}
  {% for item in phase.items %}{{ item.action }} {{ item.owner }} {{ item.completion_signal }}{% endfor %}
{% endfor %}
```

### Evidence and quality annexes

```
{% for e in evidence_log %}{{ e.control }} {{ e.source }} {{ e.collected_at }} {{ e.endpoint }}{% endfor %}
{% for q in quality_flags %}{{ q.description }} {{ q.values }}{% endfor %}
```

### AI narrative

```
{{ narrative.executive_summary }}   {{ narrative.scope_note }}
{{ narrative.conclusion }}          {{ narrative.jurisdiction_commentary }}
```

### Charts

```
{{ chart_pillar_scores }}     {{ chart_severity_distribution }}
{{ chart_maturity_radar }}    {{ chart_benchmark_comparison }}
{{ chart_residency_map }}
```

Tables use `docxtpl` row loops: `{%tr for f in findings_high %}` … `{%tr endfor %}`.

---

## 11. AI narrative design

**What it does:** turn structured findings into readable consulting prose, contextualise against
loaded regulatory content, draft the executive summary.

**What it must not do:** introduce facts, invent figures, cite regulations absent from the supplied
context, or soften a finding's severity.

Enforcement:

1. The prompt receives an explicit finding set as structured data and nothing else.
2. The system prompt states every factual claim must trace to supplied data.
3. Numeric values are injected by template substitution *after* generation. Never let the model
   write a percentage.
4. A post-generation check flags any number in the output not present in the input context.
5. Human review is mandatory before approval — enforced by workflow state, not policy.

Point 3 is the important one. The failure mode for AI-generated consulting reports is confident,
plausible, wrong figures. Structural prevention beats prompt instruction.

**Provider abstraction** exists because Azure AI Foundry is natural for a Microsoft partner but the
platform should not be hostage to it — and because a sovereignty product routing client data
through a foreign AI service without disclosure is indefensible. Log which provider generated each
block; disclose AI assistance in the report methodology.

---

## 12. Dashboard queries

```sql
SELECT cc.code, cc.name,
       COUNT(DISTINCT CASE WHEN f.final_severity IN ('critical','high')
             THEN e.customer_id END) AS failing_customers,
       COUNT(DISTINCT e.customer_id) AS assessed_customers
FROM findings_finding f
JOIN engagements_assessment a ON f.assessment_id = a.id
JOIN engagements_engagement e ON a.engagement_id = e.id
JOIN taxonomy_canonicalcontrol cc ON f.canonical_control_id = cc.id
WHERE a.status = 'completed'
GROUP BY cc.code, cc.name
ORDER BY failing_customers::float / NULLIF(assessed_customers,0) DESC;
```

**Performance.** Materialise into a `PortfolioSnapshot` table refreshed by nightly Celery beat plus
on-demand after any assessment completes. Do not compute live past ~50 customers. Index
`Finding(canonical_control, final_severity)` and `Assessment(status, completed_at)`.

**Benchmark integrity.** Never display a benchmark computed on fewer than five customers, and
always show `n`. A benchmark of one is a breach of confidence dressed as insight.

---

## 13. Authentication model

The platform authenticates to customer tenants through **one CPS-owned multi-tenant Entra
application**. There is no per-customer app registration and no customer secret is ever stored.

### 13.1 Why multi-tenant consent, not per-tenant registration

The Microsoft assessment tool creates a service principal per tenant because it is a script run on
a laptop. For a hosted platform that model is wrong on every axis:

| | Per-tenant registration | Multi-tenant consent |
|---|---|---|
| Secrets held by CPS | One per customer | One, total |
| Breach blast radius | Every customer tenant | The CPS app only |
| Customer setup | Run PowerShell, create app, copy secret | Click a link |
| Rotation | Per customer, every 30 days | One certificate, annually |
| Revocation | Ask CPS to delete it | Customer deletes the enterprise app themselves |
| Reassessment | Re-issue credentials | Nothing — consent persists |

Customer-controlled revocation is worth emphasising in security reviews. "Delete the enterprise
app and our access ends immediately, without contacting us" is a far stronger position than a
promise to purge a secret.

### 13.2 Three authentication tiers

Not every Microsoft API supports the same mechanism. Each collector declares its `auth_tier` and
the platform degrades per tier rather than failing the whole run.

| Tier | Mechanism | Covers | Customer action |
|---|---|---|---|
| **A** | Client secret, app-only | Graph, Defender, Azure ARM | Consent link, then Azure Reader role |
| **B** | Certificate, app-only | Exchange Online, Purview compliance endpoints | Directory role on the service principal |
| **C** | Delegated, device code | APIs still requiring user context (Power Platform) | Attended sign-in during the session |

**Tier A** — standard client credentials flow against the customer's tenant ID, using the CPS app
secret. Covers the large majority of collectors.

**Tier B** — the compliance surface behind `Connect-IPPSSession` requires certificate-based app-only
authentication plus the `Exchange.ManageAsApp` application permission. One certificate serves every
customer, since it authenticates the app rather than the tenant. Private key in Key Vault, pulled at
run time, written to a temp file inside the container, deleted after the run. Annual rotation, zero
customer involvement.

**Tier C** — device code flow. The consultant clicks "Authenticate Power Platform", the platform
displays a short code, the consultant reads it to the customer admin, who enters it on their own
device. Token lives in Redis for the run and is discarded. Nothing persists beyond a
`DelegatedSession` audit row.

### 13.3 The PowerShell sidecar

There is no Python SDK for the compliance surface. DLP policy inventory, label publishing policies,
retention policies and information barriers have historically been reachable only through cmdlets.

```python
class PowerShellCollector(BaseCollector):
    auth_tier = "b"
    script: str                     # "collect_purview.ps1"

    def collect(self, client, tenant):
        cert = keyvault.get_certificate(settings.EXO_CERT_NAME)
        with temp_pfx(cert) as pfx_path:
            proc = subprocess.run(
                ["pwsh", "-NoProfile", "-File", self.script_path,
                 "-AppId", settings.CPS_APP_ID,
                 "-CertificatePath", pfx_path,
                 "-Organization", tenant.primary_domain],
                capture_output=True, text=True, timeout=900,
            )
        if proc.returncode != 0:
            raise CollectorError(proc.stderr[:2000])
        return json.loads(proc.stdout)
```

Each `.ps1` connects, runs cmdlets, emits one JSON object to stdout, disconnects. No formatting, no
logic — scoring stays in Python.

Requirements: the worker image ships PowerShell 7 and `ExchangeOnlineManagement`; the sidecar runs
on its own Celery queue so a hung `Connect-IPPSSession` cannot block Graph collection; hard
subprocess timeout, because that connection can hang for a very long time unaided.

**Verify the Graph surface before building this.** Microsoft has been steadily migrating Purview
capability into Graph. Wherever Graph now covers label policies or DLP inventory, the sidecar is
unnecessary for those collectors — a meaningful simplification. Build the PowerShell path only for
what genuinely is not in Graph.

### 13.4 Consent link and callback

```
https://login.microsoftonline.com/organizations/v2.0/adminconsent
  ?client_id={CPS_APP_ID}
  &scope=https://graph.microsoft.com/.default
  &redirect_uri=https://assess.cps.co.ke/consent/callback
  &state={signed_engagement_token}
```

`state` is a signed, single-use `ConsentRequest` token binding the link to an engagement. **The
callback must validate two things**: that the state token is valid and unused, and that the
`tenant` parameter returned matches the tenant GUID on the engagement record. Omitting the second
check allows consent from an unexpected tenant to be recorded against the wrong customer.

### 13.5 The two manual customer steps

Consent alone is insufficient. Two assignments must be made to the service principal in the
customer tenant. Both appear on the post-consent page pre-filled with the customer's tenant ID, and
both are verified by the health check.

**Azure resource access** — required for any landing zone or Azure assessment:

```bash
az role assignment create \
  --assignee {CPS_APP_ID} \
  --role "Reader" \
  --scope "/providers/Microsoft.Management/managementGroups/{tenantId}"
```

**Directory role for compliance data:**

```powershell
$sp = Get-MgServicePrincipal -Filter "appId eq '{CPS_APP_ID}'"
$role = Get-MgDirectoryRole -Filter "displayName eq 'Global Reader'"
New-MgDirectoryRoleMemberByRef -DirectoryRoleId $role.Id `
  -BodyParameter @{ "@odata.id" = "https://graph.microsoft.com/v1.0/directoryObjects/$($sp.Id)" }
```

Global Reader rather than Compliance Administrator: read-only, covers the compliance surface, and
reads better on a security review.

**Do not automate these.** It is possible with `RoleManagement.ReadWrite.Directory`, but requesting
a write scope on the consent screen destroys the read-only proposition that makes consent easy.
Two copy-paste commands are the better trade.

### 13.6 Degradation

The health check probes all three tiers independently and returns something actionable:

```
Tier A (app-only)      OK   — 31 collectors ready
Tier B (certificate)   FAIL — Global Reader not assigned to service principal
                              7 Purview collectors will be skipped
Tier C (delegated)     ---  — not authenticated, 3 Power Platform collectors pending
Azure ARM              FAIL — Reader not found at Tenant Root Group scope
```

A run with only Tier A available still produces a valid Copilot readiness assessment. The report
marks unassessed sections with the reason, in the same spirit as the data quality flags. Never a
silent gap.

### 13.7 CPS-side secret handling

Two secrets exist in total: the app client secret and the Tier B certificate.

- Both in Azure Key Vault, never in the database, never in the repository
- Never logged, never rendered, never in error reports
- Certificate private key materialised only inside the container, only for the duration of a run
- Every retrieval audited with actor and purpose
- Only Platform Admin can rotate
- Rotation is a single operation with no customer involvement

**Least privilege is a sales asset.** The consent screen shows the customer exactly what they are
granting. Request only read scopes, narrowly, and list them in full in the scoping email so nothing
on that screen is a surprise. A Global Admin who encounters an unexpected write permission will stop
and escalate, and that costs a week.

---

## 14. Deployment

Azure VM (Ubuntu 24.04) in a region appropriate to data residency commitments, Docker Compose,
Nginx, Let's Encrypt.

```
nginx → gunicorn (Django) → PostgreSQL
                          → Redis → celery worker (collectors)
                                  → celery beat (purge, snapshots, reminders)
                          → LibreOffice (headless, report conversion)
```

**Data residency note.** A platform selling sovereignty assessments cannot host customer findings
in a region it would criticise a client for using. Azure has no Kenya region at the time of
writing; South Africa North is the closest African option. Choose deliberately, document it, and
disclose it in the report methodology. Clients will ask, and they should.

Backups: nightly `pg_dump` to Blob Storage, 30-day retention, weekly restore test to staging.

---

## 15. Content maintenance rhythm

| Cadence | Activity | Owner |
|---|---|---|
| Quarterly | Verify every `Regulation` against the official source; update `last_verified` | Practice Lead |
| Quarterly | Review canonical taxonomy for new controls | Practice Lead |
| On Microsoft release | Update collectors and frameworks for new service plans and APIs | Consultant |
| On Graph API change | Regression-test collectors against fixtures | Consultant |
| Annually | Full framework version review and republish | Practice Lead |
| On any legal change | New `Regulation`, set `superseded_by`, flag affected findings | Practice Lead |

Build a **staleness report** into the admin: any regulation unverified in 120 days appears on the
Practice Lead dashboard. Reports citing stale regulations carry an internal warning before
approval.

---

## 16. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| **API access refused by customer** | No assessment possible — the API-only model has no fallback | Pre-flight health check and a clear prerequisites email before every engagement. Accept that some prospects will not proceed; this is the cost of evidence-based assessment |
| **Graph or ARM API changes break collectors** | Silent wrong findings | Fixture-based regression tests; version-pin SDKs; health check surfaces schema drift |
| **Reader granted at subscription scope only, not Tenant Root Group** | Management groups invisible — no landing zone assessment is possible at all | Hard prerequisite in the scoping email, verified by pre-flight health check before the session is booked. See §16 note |
| **Custom or partner landing zone graded as non-conformant** | Insults the partner who built it; loses the room | Pattern-relative scoring per §7.1 — assess conformance to the pattern detected, never to ALZ by default |
| **Large tenant collection times out** | Run fails on exactly the customers worth the most | Batch by MG level, resumable runs, `ResponseTooLarge` handling ported from AzGovViz |
| **ALZ policy library drifts from the cached copy** | Stale drift analysis | Fetch the library at run time with a cached fallback; record the library version in the finding |
| **Vendor-neutrality challenge on sovereignty** | Loss of credibility with government and financial buyers | Disclose the Microsoft partnership in every sovereignty report; independent review of scoring rules; score honestly where Azure lacks an in-country region |
| Regulatory content goes stale | Reports cite repealed law | §15 rhythm, staleness report, `last_verified` |
| AI hallucinated figures | Client catches a wrong number | §11 structural controls; numbers injected not generated; mandatory review |
| **CPS app secret or Tier B certificate compromised** | Severe — affects every consented tenant at once | Key Vault only; never in database or repo; audited retrieval; annual certificate rotation; customers can revoke unilaterally by deleting the enterprise app |
| **Consent recorded against the wrong customer** | Wrong tenant assessed, serious confidentiality breach | Signed single-use state token, and the callback must verify the returned `tenant` matches the engagement tenant GUID (§13.4) |
| **Purview cmdlet surface changes or moves to Graph** | Sidecar scripts break silently | Confirm the Graph surface before building each sidecar collector; fixture regression tests; prefer Graph wherever it now suffices |
| **Write scope appears on the consent screen** | Global Admin escalates, engagement stalls a week | Read-only scopes only; the two role assignments stay manual rather than automated (§13.5) |
| Scope creep against existing commitments | Neither this nor CisCare ships | Phase 5 is the MVP boundary; sovereignty waits until Copilot readiness is billing |
| Cross-customer analytics leaks confidence | Client discovers their data informs a competitor's benchmark | Aggregate only; minimum n=5; never name customers; disclose in engagement terms |
| Dashboard performance collapse | Unusable at scale | Materialised snapshots from day one |
| Single maintainer | Bus factor of one | Frameworks as YAML in git; documented collector interface; CLAUDE.md |

**On vendor neutrality.** CPS is a Microsoft and Cisco partner. A sovereignty assessment that
consistently concludes the customer should stay on Microsoft will be read as marketing, particularly
by the government and regulated buyers this product targets. Two viable positions: disclose the
partnership and score genuinely — including where a foreign hyperscaler creates jurisdictional
exposure a local provider would not — or accept the product only sells into the existing Microsoft
base. The first is harder and builds a practice that outlives any one vendor relationship. Decide
before Phase 8, not after the first government client asks.

**On Azure permissions specifically.** The Azure assessment needs materially more access than the
M365 one, and the difference is structural rather than incremental. Reader at **Tenant Root Group**
scope is required for management group hierarchy, policy assignments at MG scope, and RBAC across
scopes. Reader on individual subscriptions is not sufficient and yields no landing zone assessment
whatsoever — not a degraded one, none. Many customers will initially offer subscription-level access
because that is what they are used to granting. This must be settled in scoping, verified by the
pre-flight health check, and never discovered on the day.

**On Azure as a product.** Of the three frameworks, the Azure Landing Zone and Governance Assessment
is the most commercially straightforward. Demand already exists, every Microsoft partner sells some
version of it, the findings are unambiguous, the remediation is directly billable CPS work, and it
carries none of the vendor-neutrality difficulty that sovereignty does. The cost-waste annex often
identifies more annual savings than the assessment costs. Sequenced second, ahead of sovereignty,
for exactly these reasons.

**On the API-only decision specifically.** Removing questionnaires removes the fallback. If a
customer will not grant read access, there is no degraded mode. This is a deliberate trade: the
product is more credible and far faster, but it cannot serve a prospect unwilling to connect.
Expect to lose some deals on this and price accordingly — evidence-based assessment is worth more
than a self-assessment workshop and should be sold that way.

---

## 17. Success measures

**Phase 5 (MVP):** a Copilot readiness assessment runs end to end from tenant connection to issued
report in under an hour of consultant time.

**Phase 9 (full):**
- Assessment turnaround from a day to under two hours
- Every CPS consultant able to run one without Enrico
- At least ten customers with completed assessments in the portfolio
- At least one engagement won directly off a gap surfaced by the cross-customer dashboard
- Zero reports issued containing an unreviewed AI block or a stale regulatory citation

---

## 18. Immediate next steps

1. Confirm deployment target and data residency position — affects Phase 0
2. Obtain the CPS report template `.docx` and map its placeholders against §10
3. Decide the vendor-neutrality position for the sovereignty product (§16)
4. Draft `CLAUDE.md` with working rules for AI-assisted development
5. Build Phase 0
6. Author the Copilot Readiness framework content from the existing 233-finding Kenchic output —
   that dataset is the fastest route to a populated, realistic framework with real thresholds

7. Confirm with the first Azure customer that Reader at Tenant Root Group scope is obtainable —
   if it is not, the landing zone framework has no viable pilot and Phase 6 should be resequenced
8. **Register the CPS multi-tenant Entra application and generate the Tier B certificate.** This
   gates Phase 2 and involves an internal approval that is better started early than discovered late
9. **Verify the current Graph coverage of the Purview surface** — this determines how much
   PowerShell sidecar work Phase 3 actually needs, and could remove it entirely

**Sequencing against existing commitments.** CisCare is due 4 September. Phases 0–1 are roughly
three weeks of evening work and largely mechanical. Start Phase 0 now, pause through the CisCare
submission, resume at Phase 2 in September. Do not attempt Phase 3 before CisCare ships.

**Note on the timeline.** Now 27 weeks, up from 24. The three additional weeks are the
authentication model: consent handling and three-tier auth in Phase 2, and the Tier B
certificate plus PowerShell sidecar in Phase 3. This is not scope creep — the original plan
assumed one auth mechanism, which does not exist in practice. Better to carry the cost in the
schedule than discover it in Phase 3.

**Framework release order.** Copilot Readiness first (Phase 5, MVP), Azure Landing Zone and
Governance second (Phase 6), Digital Sovereignty third (Phase 8). This order is deliberate: each
framework should be earning before the next is built, and the Azure product is both easier to sell
and free of the positioning problem sovereignty carries.
