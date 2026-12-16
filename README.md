# cps-assess

The CPS Assessment Platform. Consultants connect to a customer tenant, the
platform collects evidence through APIs, scores it against versioned frameworks,
applies a country-specific regulatory overlay, and produces a branded Word and
PDF deliverable.

Specification: [BUILD_PLAN.md](BUILD_PLAN.md).
Working rules for development: [CLAUDE.md](CLAUDE.md).
Manual field procedure, pending this platform: [ASSESSMENT_RUNBOOK.md](ASSESSMENT_RUNBOOK.md).

---

## Local development

Requires **Python 3.12** (not 3.13/3.14 — the Graph SDK is less tested there) and
Node 22 for the Tailwind build.

```powershell
# 1. Environment
py -3.12 -m venv cpvenv
.\cpvenv\Scripts\Activate.ps1
pip install -e ".[dev,collectors]"

# 2. Configuration
Copy-Item .env.example .env      # then edit

# 3. Database — SQLite by default; set DATABASE_URL for PostgreSQL
python manage.py migrate

# 4. Content
python manage.py seed_taxonomy
python manage.py seed_jurisdictions
python manage.py import_framework frameworks/copilot-readiness-1.0.yaml

# 5. Break-glass account (SSO is the normal path; see below)
python manage.py createsuperuser

# 6. Styles
npm install
npm run build:css        # or: npm run watch:css

# 7. Run
python manage.py runserver
```

Then open <http://localhost:8000/>.

### Signing in

Staff sign in with **Microsoft SSO**. There are no platform passwords: an account
is created only when the signing-in identity matches an open invitation, and the
role comes from that invitation.

Until the Entra application is registered, set nothing in `OIDC_*` and use the
superuser from step 5 at `/admin/` — that is the documented break-glass path.

To register the app, set in `.env`:

```
OIDC_RP_CLIENT_ID=...
OIDC_RP_CLIENT_SECRET=...
OIDC_TENANT_ID=...
```

with redirect URI `http://localhost:8000/oidc/callback/`.

### Running the async stack

Celery runs tasks inline in development (`CELERY_TASK_ALWAYS_EAGER=True`). To
exercise the real queues, set it to `False` and start Redis plus:

```powershell
celery -A config worker -l info -Q collectors,default,reporting --pool=solo
celery -A config worker -l info -Q sidecar --pool=solo
celery -A config beat   -l info
```

`--pool=solo` is needed on Windows; Linux uses the default prefork pool.

---

## Quality gates

```powershell
python -m pytest              # 111 tests
python -m ruff check .
python manage.py check --deploy --settings=config.settings.production
```

CI additionally checks for missing migrations, that every file in `frameworks/`
imports cleanly, and that the committed CSS bundle matches its source.

---

## What is built

| Area | State |
|---|---|
| Custom `User` + role matrix, Microsoft SSO, invitation flow | Working |
| Append-only audit log with secret scrubbing | Working |
| Customers, tenants, Azure subscriptions, branch roll-up | Working |
| Canonical taxonomy — 7 domains, 58 controls (CIS v8 + NIST CSF 2.0 + CPS sovereignty) | Seeded |
| Framework authoring, versioning, publish immutability, YAML import/export | Working |
| Consent link generation and callback with tenant-match validation | Working |
| Three-tier auth (secret / certificate / device code) and pre-flight health check | Working |
| Collector framework — registry, runner, throttle backoff, tier degradation | Working |
| 22 collectors: 9 Graph/Entra, 10 Azure ARM, 3 Purview sidecar | Working |
| Four-stage landing zone detection with pattern-relative scoring | Working |
| Evidence materialisation, supersession, consultant assertions | Working |
| Scoring engine — 4 models, weighted roll-up, blocking failures, jurisdiction overlay | Working |
| Findings, score override with mandatory reason, latent findings | Working |
| Report generation — docxtpl + LibreOffice, snapshot, approval workflow | Working |
| AI narrative provider abstraction with numeric verification | Working |
| Portfolio dashboard, gap prevalence, benchmark n≥5 guard, connection health board | Working |
| Docker Compose (web, worker, sidecar, beat, nginx), GitHub Actions CI | Written, not yet deployed |

### Known gaps

- **No report template.** `ReportTemplate` accepts a `.docx`, and the placeholder
  contract in BUILD_PLAN §10 is implemented, but CPS has not supplied the file
  yet (§18 step 2). Generation is untested against a real template.
- **Collector suite is partial.** 22 of roughly 60 collectors catalogued in §6.
  The highest-value ones are done; Defender, usage, Power Platform, Cisco and
  most of §6.3c/d remain.
- **Regulatory content is stubs only.** Country and instrument rows exist with
  `last_verified` deliberately NULL. No `JurisdictionRequirement` obligation text
  has been written — that must come from the current official instruments, not
  from memory (§15).
- **No live tenant has been collected against.** Every collector is written
  against the documented API shape but none has run in anger. Expect the usual
  first-contact corrections.
- **PDF conversion needs LibreOffice on PATH.** Absent it, Word still generates
  and the PDF step is skipped with a recorded error.
- **`vcrpy` cassettes not recorded** — collector regression tests (§9 Phase 3)
  await a real run to record fixtures from.
