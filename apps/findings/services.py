"""Finding review logic shared by the screens and the report.

Views stay thin (CLAUDE.md): what counts as a quick win, how findings are
ordered for review and how a pillar rolls up are decided here once, so the
screen a consultant works from and the report a customer reads agree.
"""

from __future__ import annotations

from django.db.models import Case, IntegerField, Value, When

from apps.core.models import SEVERITY_ORDER, FindingStatus, Level, Severity

#: Review order: what needs action first, what passed last.
STATUS_ORDER = [
    FindingStatus.FAILED,
    FindingStatus.INVESTIGATE,
    FindingStatus.NOT_LICENSED,
    FindingStatus.NOT_ASSESSED,
    FindingStatus.PASSED,
]


def _rank(field: str, values: list) -> Case:
    return Case(
        *(When(**{field: value}, then=Value(i)) for i, value in enumerate(values)),
        default=Value(len(values)),
        output_field=IntegerField(),
    )


def review_order(queryset):
    """Failed before investigate before gaps before passed; critical first within each.

    Severity is stored as text, so ordering on the column directly sorts
    alphabetically and puts "medium" above "critical". Ranking is explicit.
    """
    return queryset.annotate(
        _status_rank=_rank("status", STATUS_ORDER),
        _severity_rank=_rank("final_severity", list(reversed(SEVERITY_ORDER))),
    ).order_by("_status_rank", "_severity_rank", "control__pillar__order", "control__order")


def status_counts(findings) -> list[dict]:
    """One row per status, in review order, including zero counts."""
    counts = dict.fromkeys(STATUS_ORDER, 0)
    for finding in findings:
        counts[finding.status] = counts.get(finding.status, 0) + 1
    return [
        {"value": status, "label": FindingStatus(status).label.split(" — ")[0], "count": n}
        for status, n in counts.items()
    ]


def is_quick_win(finding) -> bool:
    """High risk, low cost, low user impact — the ZTA prioritisation view."""
    return (
        finding.status == FindingStatus.FAILED
        and finding.final_severity in (Severity.CRITICAL, Severity.HIGH)
        and finding.control.implementation_cost == Level.LOW
        and finding.control.user_impact in (Level.LOW, "")
    )


def quick_wins(findings) -> list:
    return [f for f in findings if is_quick_win(f)]


def pillar_summary(assessment, findings) -> list[dict]:
    """Score, verdict and status counts per pillar, using the engine's own roll-up."""
    from apps.scoring.engine import roll_up_pillar

    rows = []
    for pillar in assessment.pillars_in_scope:
        mine = [f for f in findings if f.control.pillar_id == pillar.pk]
        if not mine:
            continue
        result = roll_up_pillar(pillar, mine)
        rows.append(
            {
                "pk": pillar.pk,
                "code": pillar.code,
                "name": pillar.name,
                "score": result["score"],
                "verdict": result["verdict"],
                "total": len(mine),
                "failed": sum(1 for f in mine if f.status == FindingStatus.FAILED),
                "passed": sum(1 for f in mine if f.status == FindingStatus.PASSED),
                "open_questions": sum(
                    1
                    for f in mine
                    if f.status
                    in (
                        FindingStatus.INVESTIGATE,
                        FindingStatus.NOT_LICENSED,
                        FindingStatus.NOT_ASSESSED,
                    )
                ),
            }
        )
    return rows
