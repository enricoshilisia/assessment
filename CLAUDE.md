# CLAUDE.md — cps-assess

Working rules for AI-assisted development on the CPS Assessment Platform.
Read this fully before writing code. `BUILD_PLAN.md` is the specification; this
file is how to work against it.

## What this is

A Django platform CPS consultants use to run, score, report on and track customer
assessments — Microsoft 365 Copilot readiness, Azure landing zone and governance,
digital sovereignty — **entirely by reading customer environments through APIs.**

No questionnaires. No client portals. No forms sent to customers.

## Stack

- **Backend:** Django 5.2 LTS (BUILD_PLAN §3 says "5.1 LTS"; 5.1 is not an LTS
  release — 5.2 is, with support to April 2028)
- **Python:** 3.12, pinned. Matches the Microsoft Graph SDK requirements
- **DB:** PostgreSQL 16 in production; SQLite locally. Switch with `DATABASE_URL`
- **Async:** Celery 5 + Redis, four queues: `default`, `collectors`, `sidecar`, `reporting`
- **UI:** Django templates + HTMX + Tailwind (built with the Tailwind CLI, not the CDN)
- **Reports:** `docxtpl` for Word, headless LibreOffice for PDF
- **Auth:** Microsoft SSO (Entra ID via `mozilla-django-oidc`) for CPS staff

## Non-negotiable correctness rules

1. **Every finding traces to an API response at a known timestamp against a known
   tenant.** Self-assessment measures belief; API collection measures reality. If
   code produces a finding with no evidence behind it, that is a bug.

2. **Provenance is never lost.** Every finding is `verified` (read from an API),
   `stated` (entered by a named consultant) or `inferred` (derived by correlating
   API facts). This distinction is exactly what a bank's internal audit function
   will ask about.

3. **Never a silent gap.** A collector that could not run is recorded as
   `skipped`/`unauthorised` with the reason, and the report says which sections
   were not assessed. Never omit, never score zero by default.

4. **Framework content is data, never code.** Controls, scoring rules, collector
   bindings and citations live in the database and YAML. Adding a country or a
   framework must never require a deployment.

5. **Collectors know nothing about scoring.** A collector fetches a fact and emits
   a payload. Scoring rules read the payload by key. Changing a threshold is a
   content edit.

6. **Scoring expressions run in the `simpleeval` sandbox, never `eval()`.** See
   `apps/scoring/evaluator.py`. Framework authors are trusted staff, but an
   authoring mistake must not become remote code execution.

7. **Published framework versions are immutable.** Assessments pin a version. A
   later revision must never retroactively change a delivered report. Corrections
   are new versions.

8. **The audit log is append-only.** `AuditEvent.save()` refuses updates and
   `delete()` raises. Enforced in the model, not by convention.

9. **The consent callback validates two things**, and the second is easy to
   forget: the state token is valid and unused, *and* the returned `tenant`
   matches the tenant GUID on the engagement. Omitting the second lets consent
   from an unexpected tenant be recorded against the wrong customer.

10. **Numbers in reports are injected by template substitution, never generated
    by the AI layer.** The failure mode for AI-assisted consulting reports is
    confident, plausible, wrong figures. Structural prevention beats prompting.

11. **Two secrets exist in total** — the CPS app client secret and the Tier B
    certificate. Both in Key Vault. Never in the database, never in the repo,
    never logged. There is no per-customer secret anywhere in this codebase, and
    adding one would be a significant regression.

## Things that are easy to get wrong

- **"Not ALZ" is not "bad."** The framework assesses conformance to the pattern
  *detected*, not to Microsoft's template. Grading a sound partner-designed
  estate as non-compliant loses the room — especially if the partner is in it.

- **Reader at Tenant Root Group scope is mandatory for Azure**, and
  subscription-level Reader yields *no* landing zone assessment, not a degraded
  one. Verify in the pre-flight health check, never discover on the day.

- **A Global Administrator has no Azure resource access by default.** They must
  enable *Access management for Azure resources* first. This blocks more
  engagements than anything else.

- **Labels ≠ label policies.** Seven labels and zero policies means no user can
  apply any of them. Two collectors, one derived finding.

- **Consent ≠ access.** Two manual role assignments follow it (§13.5). They stay
  manual on purpose: a write scope on the consent screen makes a Global Admin
  stop and escalate, costing a week.

- **Regulatory content goes stale.** `seed_jurisdictions` deliberately leaves
  `last_verified` NULL so every instrument surfaces on the staleness report until
  a human has checked it. Never write obligation text from memory.

- **Benchmarks below n=5 are never displayed.** A benchmark of one is a breach of
  confidence dressed as insight.

## Working conventions

- **Scope each session to one app or one vertical slice.** Trying to touch
  everything wrecks context and correctness.
- **Business logic lives in `services.py`, not in views or serializers.** Views
  are thin.
- Write tests for anything touching scoring, consent or provenance.
- `autodiscover()` swallows collector import errors by design, so a broken module
  cannot take down the registry. That hides breakage — `tests/test_registry.py`
  exists to catch it. Keep it passing.
- Run `ruff check .` and `pytest` before committing. CI runs both plus a
  `makemigrations --check`.
- Rebuild the CSS bundle (`npm run build:css`) whenever templates gain new
  utility classes; CI fails if the committed bundle is stale.
- When in doubt about a domain rule, ask rather than guess — a wrong assumption
  in a client deliverable is expensive.

## Where things are

```
config/settings/{base,dev,staging,production}.py   split settings
apps/collectors/base.py                            the collector interface
apps/collectors/registry.py                        plugin registration
apps/collectors/runner.py                          orchestration, tier degradation
apps/collectors/health.py                          three-tier pre-flight check
apps/collectors/azure/alz/detector.py              four-stage ALZ detection
apps/scoring/evaluator.py                          the sandbox
apps/scoring/engine.py                             roll-up + jurisdiction overlay
apps/connections/services.py                       consent link + callback validation
apps/reporting/services.py                         docxtpl + LibreOffice
frameworks/*.yaml                                  framework content, reviewable in git
```
