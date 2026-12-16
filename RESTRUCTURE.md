# Project workspace — navigation structure

How the platform is organised for consultants, and why. Companion to
`BUILD_PLAN.md` (the specification) and `CLAUDE.md` (the working rules).

## The problem this solved

The application was organised **by system component** — collectors, findings,
reporting, usage — while consultants work **by customer engagement**. Every nav
group was a global cross-customer list, so delivering one project meant visiting
six lists and filtering each by customer. The thread connecting them existed
only in the consultant's head.

Running a Kenchic assessment previously touched eight locations across four nav
groups. It now happens in one place with six tabs.

## Hierarchy

```
Portfolio (left rail)  →  Customer  →  Project (top tabs)
```

| Level | Scope | Where |
|---|---|---|
| Portfolio | Across all customers | Left navigation rail |
| Customer | One organisation | `/customers/<slug>/` |
| Project | One job for one customer | `/projects/<reference>/<tab>/` |

## Naming

**"Project" in the UI, `Engagement` in the database.** Renaming the model would
be a large, risky migration for no functional gain, and `reference`
(`CPS-2026-0142`) is already the identifier consultants say out loud. The label
changed; the schema did not.

## The six phases

Delivery order, as tabs inside the project page:

| Tab | Answers | Key source |
|---|---|---|
| **Scope** | What are we assessing, for whom? | `projects/scope.html` |
| **Connect** | Can we read their environment? | `projects/connect.html` |
| **Collect** | What did we actually read? | `projects/collect.html` |
| **Assess** | What did it mean? | `projects/assess.html` |
| **Usage** | What are they paying for? | `projects/usage.html` |
| **Report** | What do we hand over? | `projects/report.html` |

Phase state is computed in `apps/engagements/phases.py` from what actually
exists — not from a status field someone remembered to update.

### Phase states

| State | Meaning | Example |
|---|---|---|
| `done` | Complete, nothing outstanding | 57 collectors, all OK |
| `active` | In progress right now | Collection running |
| `attention` | Finished with gaps that must be visible | 3 collectors unauthorised |
| `blocked` | Cannot proceed | Tenant has no consent |
| `pending` | Not started | No report yet |

`attention` exists because of rule 3 — **never a silent gap.** A collection that
finished with three unauthorised collectors must not read as complete. The
report has to state which sections were not assessed, and the navigation says so
first.

## Two deliberate design decisions

### 1. State is information, never permission

Every tab is always clickable. Consultants legitimately work out of order —
re-running collection after a report is drafted is normal, not an error — and a
UI that blocks it is wrong about the job rather than protective.

The tab strip shows state and the page suggests a next action. Neither gates.
`tests/test_project_workspace.py::test_every_tab_is_reachable_on_an_empty_project`
enforces this.

### 2. Shared tabs, framework switcher

One collection run serves every framework on a project (BUILD_PLAN §2.4). So
Scope, Connect and Collect are genuinely shared and never show a framework
switcher — showing one would imply a separation that does not exist. Assess and
Report are per-framework and show a switcher when there is more than one.

## What stays portfolio-level, and why

Three things deliberately did **not** move into projects:

- **Latent / adjacent findings** — §9c exists to surface gaps *outside* the
  current scope. Forcing them into a project destroys the mechanism.
- **Benchmarks** — cross-customer by definition, and never displayed below n=5
  (§12). A benchmark of one is a breach of confidence dressed as insight.
- **Frameworks, taxonomy, regulations** — shared content, per rule 4. Adding a
  country or framework must never require a deployment, and it is not
  per-customer data.

**Usage and licensing** briefly had its own rail group. That was the same
mistake this restructure fixes — organising by where the code lives rather than
where the work happens. A licence position belongs to one project. It is now the
Usage tab, and `tests/test_usage.py::test_usage_is_not_a_global_nav_group`
keeps it there.

## URLs

```
/projects/CPS-2026-0142/scope/
/projects/CPS-2026-0142/connect/
/projects/CPS-2026-0142/collect/
/projects/CPS-2026-0142/assess/
/projects/CPS-2026-0142/usage/
/projects/CPS-2026-0142/report/
```

Keyed by reference, not primary key: a pasted URL is self-describing.

`/engagements/<pk>/` 301-redirects to the workspace, optionally to a named tab
via `?tab=collect`. Bookmarks and links pasted into Teams outlive a restructure.

## HTMX usage

| Interaction | Endpoint | Why |
|---|---|---|
| Project search / filter | `engagements:list` | Keeps focus in the search box |
| Consultant assertions | `engagements:save_assertion` | Saved ~15 full-page reloads |
| Findings severity filter | `projects:findings_table` | Preserves scroll position |
| Collection progress | `collectors:run_progress` | Polls, stops on terminal state |

The assertion form previously posted and reloaded the whole page for each of
about fifteen assertions, losing scroll position every time.

## Files

```
apps/engagements/phases.py            phase state computation
apps/engagements/project_views.py     the six tab views + HTMX partials
apps/engagements/project_urls.py      reference-keyed routes
templates/projects/base.html          workspace shell: header, tabs, switcher
templates/projects/_tabs.html         the phase tab strip
templates/projects/<tab>.html         one per phase
tests/test_project_workspace.py       33 tests
```

## Not yet done

- **Customer page rework** — project cards with phase state, so the customer
  view answers "what is in flight for this client".
- **Assess tab scoring trigger** — scoring is currently started elsewhere.
- **Bulk actions on the project list** — archive, reassign lead.
