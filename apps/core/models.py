"""Shared abstract bases and choice sets used across the platform."""

from django.db import models


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Severity(models.TextChoices):
    CRITICAL = "critical", "Critical"
    HIGH = "high", "High"
    MEDIUM = "medium", "Medium"
    LOW = "low", "Low"
    INFO = "info", "Informational"


#: Ascending order of seriousness — used by escalate() and for sorting.
SEVERITY_ORDER = [
    Severity.INFO,
    Severity.LOW,
    Severity.MEDIUM,
    Severity.HIGH,
    Severity.CRITICAL,
]


def escalate(severity: str, steps: int = 1) -> str:
    """Raise a severity by ``steps``, capped at critical.

    Used by the jurisdiction overlay (BUILD_PLAN §8): a mandatory statutory
    obligation that is failed escalates the finding rather than merely
    reweighting it.
    """
    try:
        index = SEVERITY_ORDER.index(severity)
    except ValueError:
        return severity
    return SEVERITY_ORDER[min(index + steps, len(SEVERITY_ORDER) - 1)]


class Priority(models.TextChoices):
    P1 = "p1", "P1 — immediate"
    P2 = "p2", "P2 — this quarter"
    P3 = "p3", "P3 — this year"
    P4 = "p4", "P4 — monitor"


class Provenance(models.TextChoices):
    """Evidence source, shown against every finding in the report (§1.3)."""

    VERIFIED = "verified", "Verified — read from an API"
    STATED = "stated", "Stated — entered by a consultant"
    INFERRED = "inferred", "Inferred — derived from multiple API facts"


class FindingStatus(models.TextChoices):
    """What a control's outcome means, independent of its score.

    Mirrors the Microsoft Zero Trust Assessment's result states. Only passed and
    failed findings carry a score; the other three are reported, never averaged.
    """

    PASSED = "passed", "Passed"
    FAILED = "failed", "Failed"
    INVESTIGATE = "investigate", "Investigate — needs consultant judgement"
    NOT_ASSESSED = "not_assessed", "Not assessed — evidence not collected"
    NOT_LICENSED = "not_licensed", "Not licensed — capability absent from tenant"


class Level(models.TextChoices):
    """Low/medium/high, used for a control's user impact and implementation cost."""

    LOW = "low", "Low"
    MEDIUM = "medium", "Medium"
    HIGH = "high", "High"


class EvidenceSource(models.TextChoices):
    COLLECTOR = "collector", "API collector"
    ASSERTION = "assertion", "Consultant assertion"
    DERIVED = "derived", "Derived from multiple collectors"


class Effort(models.TextChoices):
    QUICK = "quick", "Quick win"
    PROJECT = "project", "Project"
    COMMERCIAL = "commercial", "Commercial decision"


class SizeBand(models.TextChoices):
    MICRO = "micro", "Under 50 staff"
    SMALL = "small", "50–250 staff"
    MEDIUM = "medium", "250–1,000 staff"
    LARGE = "large", "1,000–5,000 staff"
    ENTERPRISE = "enterprise", "Over 5,000 staff"


class AuthTier(models.TextChoices):
    """BUILD_PLAN §13.2. Collectors declare a tier; the platform degrades per tier."""

    A = "a", "A — app-only, client secret"
    B = "b", "B — app-only, certificate"
    C = "c", "C — delegated, device code"
