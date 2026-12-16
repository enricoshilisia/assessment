"""Report generation. BUILD_PLAN §5.10, §10, §2.5.

The CPS-supplied .docx is a docxtpl template and is authoritative — the platform
never repositions anything. PDF is a LibreOffice conversion of the generated
Word, guaranteeing the two match.
"""

from __future__ import annotations

import datetime as dt
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.files import File
from django.utils import timezone

from apps.core.models import FindingStatus, Severity
from apps.findings.models import Finding
from apps.findings.services import quick_wins, review_order

if TYPE_CHECKING:
    # Import-time only: models.py imports nothing from here, but keeping the
    # runtime import out avoids any chance of a cycle as this module grows.
    from .models import Report

logger = logging.getLogger(__name__)


class ReportGenerationError(Exception):
    """Generation failed in a way the consultant needs to see."""


# --------------------------------------------------------------------------
# Context
# --------------------------------------------------------------------------


def build_context(report) -> dict:
    """Assemble the §10 template placeholder contract."""
    engagement = report.engagement
    customer = engagement.customer
    assessments = list(report.assessments.select_related("framework", "tenant", "collection_run"))

    # review_order ranks severity explicitly; ordering on the text column put
    # "high" above "critical" in the roadmap.
    findings = list(
        review_order(Finding.objects.filter(assessment__in=assessments)).select_related(
            "control__pillar", "canonical_control"
        )
    )

    # Investigate findings carry a provisional severity but are questions, not
    # conclusions, so they are listed on their own rather than among failures.
    concluded = [f for f in findings if f.status != FindingStatus.INVESTIGATE]
    by_severity = {
        level: [f for f in concluded if f.final_severity == level] for level, _ in Severity.choices
    }

    scored = [a for a in assessments if a.overall_score is not None]
    overall = (
        round(sum(float(a.overall_score) for a in scored) / len(scored), 1) if scored else None
    )
    # One framework has one verdict. Several use different scoring models, so
    # their verdicts are not averaged; each appears in its own row instead.
    overall_verdict = scored[0].verdict if len(scored) == 1 else ""
    collected = [
        a.collection_run.finished_at or a.collection_run.created_at
        for a in assessments
        if a.collection_run_id
    ]

    return {
        "customer": {
            "name": customer.name,
            "legal_name": customer.legal_name,
            "country": customer.country.name,
            "industry": customer.industry.name if customer.industry else "",
            "size_band": customer.get_size_band_display() if customer.size_band else "",
        },
        "engagement": {
            "reference": engagement.reference,
            "title": engagement.title,
            "country": engagement.country.name,
            "started_on": engagement.started_on,
        },
        "report": {
            "reference": report.reference,
            "version": report.version,
            "issued_date": _long_date(timezone.now()),
            "classification": "Confidential to the client",
        },
        "consultant": {
            "full_name": report.generated_by.full_name,
            "job_title": report.generated_by.job_title,
            "signature_block": report.generated_by.signature_block,
        },
        "approver": {
            "full_name": report.approved_by.full_name if report.approved_by else "",
        },
        "overall_score": overall,
        "overall_verdict": overall_verdict,
        "control_count": len(findings),
        "severity_counts": {
            level: sum(
                1
                for f in concluded
                if f.status == FindingStatus.FAILED and f.final_severity == level
            )
            for level, _ in Severity.choices
        },
        "collected_on": _long_date(max(collected)) if collected else "",
        "overall_maturity": next((a.maturity_level for a in assessments if a.maturity_level), ""),
        "assessments": [
            {
                "framework_name": a.framework.name,
                "framework_version": a.framework.version,
                "score": float(a.overall_score) if a.overall_score is not None else None,
                "verdict": a.verdict,
                "tenant": a.tenant.label,
            }
            for a in assessments
        ],
        "pillars": _pillar_rows(assessments, findings),
        "findings_critical": [_finding_row(f) for f in by_severity[Severity.CRITICAL]],
        "findings_high": [_finding_row(f) for f in by_severity[Severity.HIGH]],
        "findings_medium": [_finding_row(f) for f in by_severity[Severity.MEDIUM]],
        "findings_low": [_finding_row(f) for f in by_severity[Severity.LOW]],
        "findings_all": [_finding_row(f) for f in findings],
        "blocking_findings": [_finding_row(f) for f in findings if f.is_blocking],
        "findings_investigate": [
            _finding_row(f) for f in findings if f.status == FindingStatus.INVESTIGATE
        ],
        # §13.6 — never a silent gap: what could not be assessed, and why.
        "findings_not_licensed": [
            _finding_row(f) for f in findings if f.status == FindingStatus.NOT_LICENSED
        ],
        "findings_not_assessed": [
            _finding_row(f) for f in findings if f.status == FindingStatus.NOT_ASSESSED
        ],
        "quick_wins": [_finding_row(f) for f in quick_wins(findings)],
        "status_summary": {
            status: sum(1 for f in findings if f.status == status)
            for status in FindingStatus.values
        },
        "roadmap": _roadmap(findings),
        # §1.3 — every finding's source and collection timestamp.
        "evidence_log": _evidence_log(findings),
        # §5.8 — unresolved conflicts, surfaced rather than silently resolved.
        "quality_flags": _quality_flags(assessments),
        "narrative": _narrative(report),
        "methodology_note": _methodology_note(report),
        # §16 — e.g. the Microsoft partnership disclosure on sovereignty reports.
        "disclosures": list(
            dict.fromkeys(
                a.framework.report_disclosure.strip()
                for a in assessments
                if a.framework.report_disclosure.strip()
            )
        ),
        "jurisdiction": _jurisdiction_annex(engagement.country, findings),
    }


def _jurisdiction_annex(country, findings) -> dict:
    """Which laws were considered, how current they are, and what was applied.

    Proposed mappings are counted, never listed as obligations: they have not
    been verified, and a report must not present an unverified reading of a
    statute as a finding about it.
    """
    from apps.jurisdictions.models import JurisdictionRequirement, Regulation

    regulations = Regulation.objects.filter(country=country, superseded_by__isnull=True)
    covered = {f.canonical_control_id for f in findings if f.canonical_control_id}
    requirements = JurisdictionRequirement.objects.filter(
        country=country, canonical_id__in=covered
    ).select_related("canonical", "regulation")
    applied = [r for r in requirements if not r.is_proposed]
    return {
        "country": country.name,
        "regulations": [
            {
                "short_name": r.short_name,
                "full_title": r.full_title,
                "regulator": r.regulator,
                "last_verified": r.last_verified,
                "status": "verified" if not r.is_stale else "not recently verified",
            }
            for r in regulations
        ],
        "applied": [
            {
                "control": r.canonical.code,
                "control_name": r.canonical.name,
                "obligation": r.obligation,
                "citation": r.citation,
                "is_mandatory": r.is_mandatory,
            }
            for r in applied
        ],
        "pending_count": sum(1 for r in requirements if r.is_proposed),
    }


# Presentation hints for the template's cell shading. A branded template is
# free to ignore them; they carry no meaning beyond colour.
SEVERITY_COLOURS = {
    Severity.CRITICAL: "8E192E",
    Severity.HIGH: "C50F1F",
    Severity.MEDIUM: "BC4B09",
    Severity.LOW: "0F6CBD",
    Severity.INFO: "616161",
}
STATUS_COLOURS = {
    FindingStatus.PASSED: "107C10",
    FindingStatus.FAILED: "C50F1F",
    FindingStatus.INVESTIGATE: "BC4B09",
    FindingStatus.NOT_LICENSED: "616161",
    FindingStatus.NOT_ASSESSED: "616161",
}


def _long_date(value) -> str:
    """26 November 2026: unambiguous whichever side of the Atlantic reads it."""
    return f"{value.day} {value:%B %Y}"


def _clean(text) -> str:
    """Folded YAML leaves trailing newlines, which docxtpl renders as line breaks."""
    return " ".join((text or "").split())


def _finding_row(finding) -> dict:
    return {
        "code": finding.control.code,
        "title": _clean(finding.title),
        "observation": _clean(finding.observation),
        "recommendation": _clean(finding.recommendation),
        "remediation": _clean(finding.control.remediation),
        "reference_url": finding.control.reference_url,
        "jurisdiction_note": _clean(finding.jurisdiction_note),
        "severity": finding.get_final_severity_display(),
        "severity_colour": SEVERITY_COLOURS.get(finding.final_severity, "616161"),
        "status_colour": STATUS_COLOURS.get(finding.status, "616161"),
        "priority": finding.get_priority_display(),
        "effort": finding.get_effort_display(),
        "provenance": finding.get_provenance_display(),
        "status": finding.get_status_display(),
        "user_impact": finding.get_user_impact_display() if finding.user_impact else "",
        "minimum_licence": finding.control.minimum_licence,
        "external_reference": finding.control.external_reference,
        "pillar": finding.control.pillar.name,
        "score": float(finding.final_score) if finding.final_score is not None else None,
        "is_overridden": finding.is_overridden,
    }


def _pillar_rows(assessments, findings) -> list[dict]:
    """The engine's weighted roll-up, so the report matches the Assess screen."""
    from apps.findings.services import pillar_summary

    rows = []
    for assessment in assessments:
        mine = [f for f in findings if f.assessment_id == assessment.pk]
        for row in pillar_summary(assessment, mine):
            pillar_findings = [f for f in mine if f.control.pillar_id == row["pk"]]
            rows.append(
                {
                    "name": row["name"],
                    "code": row["code"],
                    "framework": assessment.framework.name,
                    "score": float(row["score"]) if row["score"] is not None else None,
                    "verdict": row["verdict"],
                    "finding_count": row["total"],
                    "failed": row["failed"],
                    "passed": row["passed"],
                    "open_questions": row["open_questions"],
                    "critical_count": sum(
                        1
                        for f in pillar_findings
                        if f.status == FindingStatus.FAILED
                        and f.final_severity == Severity.CRITICAL
                    ),
                }
            )
    return rows


def _roadmap(findings) -> list[dict]:
    """Group findings into phases for the §10 roadmap loop."""
    phases: dict[int, list] = {}
    for finding in findings:
        # Only failures go on the roadmap: an investigate item needs a
        # conclusion before it needs an action.
        if finding.status != FindingStatus.FAILED or finding.final_severity == Severity.INFO:
            continue
        phase = finding.phase or {"critical": 1, "high": 1, "medium": 2}.get(
            finding.final_severity, 3
        )
        phases.setdefault(phase, []).append(finding)

    labels = {1: "Immediate", 2: "Near term", 3: "Planned"}
    timeframes = {1: "0–30 days", 2: "1–3 months", 3: "3–12 months"}
    return [
        {
            "number": number,
            "label": labels.get(number, f"Phase {number}"),
            "timeframe": timeframes.get(number, ""),
            "items": [
                {
                    "code": f.control.code,
                    "control": f.control.name,
                    "severity": f.get_final_severity_display(),
                    "severity_colour": SEVERITY_COLOURS.get(f.final_severity, "616161"),
                    "action": _clean(f.control.remediation) or _clean(f.recommendation) or f.title,
                    "owner": "",
                    "completion_signal": f"{f.control.code} passes on re-assessment",
                }
                for f in items
            ],
        }
        for number, items in sorted(phases.items())
    ]


def _evidence_log(findings) -> list[dict]:
    log = []
    for finding in findings:
        evidence = finding.evidence
        if evidence is None:
            continue
        log.append(
            {
                "control": finding.control.code,
                "source": finding.get_provenance_display(),
                "collected_at": evidence.collected_at,
                "collected": f"{evidence.collected_at.astimezone(dt.UTC):%d %b %Y %H:%M} UTC",
                "endpoint": evidence.endpoint,
                "stated_by": evidence.stated_by.full_name if evidence.stated_by else "",
            }
        )
    return sorted(log, key=lambda row: row["control"])


def _quality_flags(assessments) -> list[dict]:
    from apps.collectors.models import DataQualityFlag

    run_ids = {a.collection_run_id for a in assessments if a.collection_run_id}
    return [
        {
            "description": flag.description,
            "values": flag.values,
            "severity": flag.get_severity_display(),
        }
        for flag in DataQualityFlag.objects.filter(run_id__in=run_ids, resolved_by__isnull=True)
    ]


def _narrative(report) -> dict:
    return {block.target: block.final_content for block in report.narrative_blocks.all()}


def _methodology_note(report) -> str:
    """Disclosure obligations from §11 and §16, stated in every report."""
    provider = settings.AI_NARRATIVE_PROVIDER
    parts = [
        "Findings in this report were collected by reading the client's environment "
        "through published administrative APIs. No business data was extracted; only "
        "configuration metadata and aggregate counts. Every finding is marked "
        "Verified (read from an API), Stated (entered by a named consultant) or "
        "Inferred (derived by correlating multiple API facts).",
    ]
    if provider and provider != "null":
        parts.append(
            "Narrative sections were drafted with AI assistance and reviewed by a "
            "named consultant before issue. All numeric values are inserted from "
            "collected data, not generated."
        )
    parts.append(
        f"{settings.PLATFORM_ORG} is a Microsoft partner. Scoring is applied "
        f"consistently regardless of vendor."
    )
    return " ".join(parts)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def render_docx(report, context: dict) -> Path:
    """Render the template to a .docx in a temporary location."""
    from docx.shared import Mm
    from docxtpl import DocxTemplate, InlineImage

    template_path = Path(report.template.docx_file.path)
    if not template_path.exists():
        raise ReportGenerationError(f"Template file missing at {template_path}.")

    document = DocxTemplate(str(template_path))

    # Logos are InlineImages sized by the template, which is authoritative (§10).
    customer = report.engagement.customer
    if customer.logo:
        try:
            context["customer_logo"] = InlineImage(document, customer.logo.path, width=Mm(40))
        except Exception as exc:
            logger.warning("Could not embed customer logo: %s", exc)
            context["customer_logo"] = ""
    else:
        context["customer_logo"] = ""

    document.render(context)

    output = Path(tempfile.mkdtemp()) / f"{report.reference}.docx"
    document.save(str(output))
    return output


def convert_to_pdf(docx_path: Path) -> Path:
    """PDF is a conversion of the Word, guaranteeing they match (§3)."""
    output_dir = docx_path.parent
    try:
        process = subprocess.run(
            [
                settings.LIBREOFFICE_BINARY,
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                str(output_dir),
                str(docx_path),
            ],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except FileNotFoundError as exc:
        raise ReportGenerationError(
            f"LibreOffice not found at {settings.LIBREOFFICE_BINARY!r}. "
            f"The Word document was generated; PDF conversion was skipped."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise ReportGenerationError("LibreOffice conversion timed out.") from exc

    pdf_path = output_dir / f"{docx_path.stem}.pdf"
    if not pdf_path.exists():
        raise ReportGenerationError(f"LibreOffice produced no PDF: {process.stderr[:500]}")
    return pdf_path


def generate(report) -> Report:
    """Full generation: context, Word, PDF, snapshot."""
    from .models import ReportStatus

    context = build_context(report)

    try:
        docx_path = render_docx(report, context)
    except Exception as exc:
        report.status = ReportStatus.DRAFT
        report.generation_error = f"{exc.__class__.__name__}: {exc}"
        report.save(update_fields=["status", "generation_error", "updated_at"])
        raise ReportGenerationError(str(exc)) from exc

    with docx_path.open("rb") as fh:
        report.docx_file.save(docx_path.name, File(fh), save=False)

    # A missing LibreOffice must not lose the Word document that did generate.
    try:
        pdf_path = convert_to_pdf(docx_path)
        with pdf_path.open("rb") as fh:
            report.pdf_file.save(pdf_path.name, File(fh), save=False)
    except ReportGenerationError as exc:
        logger.warning("PDF conversion failed for %s: %s", report.reference, exc)
        report.generation_error = str(exc)

    # BUILD_PLAN §2.5 — the snapshot is what makes an issued report immutable.
    report.snapshot = _serialisable(context)
    report.status = ReportStatus.DRAFT
    report.save()
    return report


def _serialisable(value):
    """Make the context JSON-safe for the snapshot field."""
    import datetime
    from decimal import Decimal

    if isinstance(value, dict):
        return {k: _serialisable(v) for k, v in value.items() if not k.endswith("_logo")}
    if isinstance(value, (list, tuple)):
        return [_serialisable(v) for v in value]
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
