"""The generated Word template renders, including the Zero Trust sections.

A malformed docxtpl tag surfaces only at render time — in front of a
consultant, on report day. This renders the generated template against a
context shaped like build_context's output and reads the text back.
"""

from docx import Document
from docxtpl import DocxTemplate

from apps.core.models import FindingStatus
from apps.reporting.management.commands.seed_report_template import build_template_document


def _row(code, title, **extra):
    return {
        "code": code,
        "title": title,
        "observation": f"{title} observed.",
        "recommendation": f"Fix {title}.",
        "jurisdiction_note": "",
        "remediation": f"Remediate {title}.",
        "reference_url": "",
        "severity": "High",
        "severity_colour": "C50F1F",
        "status_colour": "C50F1F",
        "priority": "P2",
        "effort": "Quick win",
        "provenance": "Verified",
        "status": "Failed",
        "user_impact": "Low",
        "minimum_licence": "",
        "external_reference": "Microsoft ZTA 21796",
        "pillar": "Identity",
        "score": 0.0,
        "is_overridden": False,
        **extra,
    }


def _context():
    failing = _row("ZT-AC-02", "Legacy authentication is blocked")
    return {
        "customer": {"name": "Kenchic"},
        "engagement": {"title": "Zero Trust"},
        "report": {
            "reference": "R-1",
            "version": 1,
            "issued_date": "2026-11-26",
            "classification": "Confidential",
        },
        "consultant": {"full_name": "A Consultant", "job_title": "Lead"},
        "approver": {"full_name": ""},
        "customer_logo": "",
        "narrative": {"executive_summary": "", "scope_note": "", "conclusion": ""},
        "methodology_note": "",
        "overall_score": 41.0,
        "overall_verdict": "Weak",
        "overall_maturity": "",
        "control_count": 4,
        "severity_counts": {"critical": 0, "high": 1, "medium": 0, "low": 0, "info": 0},
        "collected_on": "26 November 2026",
        "assessments": [],
        "pillars": [],
        "findings_critical": [],
        "findings_high": [failing],
        "findings_medium": [],
        "findings_low": [],
        "findings_all": [failing],
        "blocking_findings": [],
        "quick_wins": [failing],
        "findings_investigate": [
            _row("ZT-SO-05", "A SIEM collects security events", status="Investigate")
        ],
        "findings_not_licensed": [
            _row(
                "ZT-AC-07",
                "High-risk users are restricted",
                minimum_licence="Microsoft Entra ID P2",
            )
        ],
        "findings_not_assessed": [_row("ZT-RK-01", "High-risk users are triaged")],
        "status_summary": dict.fromkeys(FindingStatus.values, 0) | {"failed": 1},
        "roadmap": [
            {
                "number": 1,
                "label": "Immediate",
                "timeframe": "0–30 days",
                "items": [
                    {
                        "code": "ZT-AC-02",
                        "control": "Legacy authentication is blocked",
                        "severity": "High",
                        "severity_colour": "C50F1F",
                        "action": "Block legacy authentication.",
                        "owner": "",
                        "completion_signal": "ZT-AC-02 passes on re-assessment",
                    }
                ],
            }
        ],
        "evidence_log": [
            {
                "control": "ZT-AC-02",
                "source": "Verified",
                "collected": "26 Nov 2026 08:14 UTC",
                "endpoint": "/identity/conditionalAccess/policies",
                "stated_by": "",
            }
        ],
        "quality_flags": [],
        "disclosures": ["CPS is a Microsoft partner."],
        "jurisdiction": {
            "country": "Kenya",
            "regulations": [
                {
                    "full_title": "The Data Protection Act, 2019",
                    "regulator": "ODPC",
                    "status": "not recently verified",
                    "last_verified": None,
                }
            ],
            "applied": [
                {
                    "control": "SOV-004",
                    "control_name": "No unauthorised cross-border replication",
                    "obligation": "Reviewed obligation.",
                    "citation": "s.48",
                    "is_mandatory": True,
                }
            ],
            "pending_count": 10,
        },
    }


def _all_text(path) -> str:
    """Body paragraphs and every table cell: most content now lives in tables."""
    document = Document(str(path))
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            seen = set()
            for cell in row.cells:
                if id(cell._tc) in seen:  # merged cells repeat
                    continue
                seen.add(id(cell._tc))
                parts.append(cell.text)
    return "\n".join(parts)


def _render(tmp_path, context):
    template_path = tmp_path / "template.docx"
    build_template_document(template_path)
    document = DocxTemplate(str(template_path))
    document.render(context)
    output = tmp_path / "out.docx"
    document.save(str(output))
    return _all_text(output)


def test_generated_template_renders_every_section(tmp_path):
    text = _render(tmp_path, _context())

    assert "Weak" in text and "41.0" in text  # summary tiles
    assert "4 controls were evaluated: 1 failed and 0 passed" in text
    assert "Remediate Legacy authentication is blocked." in text  # quick win + card
    assert "Equivalent check: Microsoft ZTA 21796" in text
    assert "ZT-SO-05" in text and "A SIEM collects security events" in text  # investigate
    assert "Microsoft Entra ID P2" in text  # coverage annex: not licensed
    assert "High-risk users are triaged" in text  # coverage annex: not assessed
    assert "Phase 1: Immediate (0–30 days)" in text
    assert "Block legacy authentication." in text
    assert "26 Nov 2026 08:14 UTC" in text  # evidence log
    assert "CPS is a Microsoft partner." in text
    assert "Annex D: Jurisdiction (Kenya)" in text
    assert "The Data Protection Act, 2019" in text and "not recently verified" in text
    assert "Reviewed obligation. (mandatory)" in text
    assert "10 further potential obligations are awaiting legal verification" in text
    assert "{%" not in text and "{{" not in text


def test_empty_sections_say_so_rather_than_vanish(tmp_path):
    """Never a silent gap: an empty list prints a sentence, not a blank heading."""
    context = _context() | {
        "quick_wins": [],
        "findings_investigate": [],
        "findings_not_licensed": [],
        "findings_not_assessed": [],
        "quality_flags": [],
        "roadmap": [],
    }
    text = _render(tmp_path, context)

    assert "None identified." in text
    assert "Every collected control reached a conclusion." in text
    assert "Every control's licence prerequisite is held." in text
    assert "Evidence was collected for every control in scope." in text
    assert "No conflicts between sources were detected." in text
    assert "No remediation is required" in text
    assert "{%" not in text and "{{" not in text
