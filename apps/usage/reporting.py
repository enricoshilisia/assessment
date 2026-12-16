"""The renewal report — Word, and PDF by conversion.

Rule 10 governs this file. Every number reaching the document is injected by
template substitution from a value read out of the database; nothing here asks
an AI layer to produce a figure, and nothing computes one inline in a sentence.
The failure mode for AI-assisted consulting reports is confident, plausible,
wrong numbers, and a wrong figure in a renewal conversation costs the customer
money and CPS the relationship.

Where the platform has no docx template configured yet, this falls back to
generating a plain document with python-docx so the deliverable still exists.
That fallback is unbranded on purpose — it should look provisional, because it is.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from .services import blocked_candidates, reclaim_candidates, summarise

logger = logging.getLogger(__name__)

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def build_context(run) -> dict:
    """Every value the template can substitute.

    Flat and pre-formatted: the template does no arithmetic, so a figure cannot
    diverge between the document and the workbook.
    """
    data = summarise(run)
    candidates = reclaim_candidates(run)
    blocked = list(blocked_candidates(run))
    saving = data["estimated_annual_saving"]

    return {
        "customer_name": str(getattr(run.tenant, "customer", run.tenant)),
        "tenant_name": str(run.tenant),
        "collected_at": run.collected_at.strftime("%d %B %Y"),
        "period": run.period,
        "dormant_threshold_days": data["dormant_threshold_days"],
        "total_users": data["total_users"],
        "licensed_users": data["licensed_users"],
        "active_users": data["active_users"],
        "utilisation_pct": data["utilisation_pct"],
        "reclaimable_seats": data["reclaimable"],
        "blocked_seats": data["blocked"],
        "unassigned_seats": data["unassigned_seats"],
        "currency": data["currency"],
        # "Not priced" rather than 0 — a zero here reads as "no saving found",
        # which is a different and false statement.
        "estimated_annual_saving": f"{saving:,.0f}" if saving is not None else "Not priced",
        "is_priced": saving is not None,
        "unpriced_skus": ", ".join(data["unpriced_skus"]),
        "names_concealed": data["names_concealed"],
        "sign_in_data_available": data["sign_in_data_available"],
        "coverage_notes": data["coverage_notes"],
        "has_coverage_gaps": bool(data["coverage_notes"]),
        "sku_rows": [
            {
                "product": sku.display_name,
                "sku": sku.sku_part_number,
                "purchased": sku.purchased,
                "assigned": sku.assigned,
                "unassigned": sku.unassigned,
                "active": sku.active,
                "reclaimable": sku.reclaimable,
                "utilisation": f"{sku.utilisation_pct}%"
                if sku.utilisation_pct is not None
                else "—",
                "annual_saving": f"{sku.annual_saving:,.0f}"
                if sku.annual_saving is not None
                else "Not priced",
                "renewal": sku.renewal_date.strftime("%d %b %Y") if sku.renewal_date else "—",
            }
            for sku in data["skus"]
        ],
        "candidate_rows": [
            {
                "upn": u.upn,
                "name": u.display_name,
                "department": u.department,
                "licences": ", ".join(u.sku_names),
                "reason": u.get_reclaim_category_display(),
                "days_inactive": u.days_inactive if u.days_inactive is not None else "No signal",
            }
            for u in candidates
        ],
        "blocked_rows": [
            {
                "upn": u.upn,
                "name": u.display_name,
                "reason": u.get_block_reason_display(),
            }
            for u in blocked
        ],
        "methodology": _methodology(data),
    }


def _methodology(data: dict) -> str:
    """How the figures were derived, in the customer's own document.

    Not boilerplate. A customer asked to remove 140 licences will ask how
    "inactive" was decided, and the answer belongs in the deliverable rather
    than in a consultant's memory.
    """
    parts = [
        f"Every figure in this report was read from the Microsoft 365 Graph and "
        f"Exchange Online APIs on {data['run'].collected_at:%d %B %Y}. No data was "
        f"supplied by questionnaire and no figure was estimated.",
        f"A seat is treated as dormant when it shows no sign-in and no activity in "
        f"Exchange, Teams, OneDrive or SharePoint for {data['dormant_threshold_days']} "
        f"or more days. That threshold clears a full leave cycle deliberately.",
        "Activity is taken from the Microsoft 365 usage reports rather than from "
        "Exchange mailbox logon times: background mailbox processes update logon "
        "times and make unused mailboxes appear active.",
        "Mailboxes under litigation or in-place hold, shared mailboxes, "
        "group-assigned licences and accounts created inside the last 30 days are "
        "excluded from the reclaim list regardless of activity, and are listed "
        "separately so the totals reconcile.",
    ]

    if not data["sign_in_data_available"]:
        parts.append(
            "Entra sign-in data was not available for this tenant, so dormancy rests "
            "on workload activity alone. A user who signs in but uses no Office "
            "workload may be listed as inactive; verify before acting."
        )
    if data["names_concealed"]:
        parts.append(
            "This tenant conceals user names in usage reports, so per-user rows "
            "cannot be attributed to named staff. The totals remain valid; the "
            "individual list does not. Clearing that setting and re-running produces "
            "an attributable report."
        )
    if data["unpriced_skus"]:
        parts.append(
            "No unit price was recorded for "
            f"{data['unpriced_skus']}, so those SKUs contribute nothing to the "
            "estimated saving. Microsoft does not expose per-tenant pricing; prices "
            "are entered by a CPS consultant from the customer's own agreement."
        )
    return "\n\n".join(parts)


def build_usage_document(run, *, as_pdf: bool = False) -> tuple[bytes, str, str]:
    """Render the renewal report. Returns (bytes, filename, content type)."""
    context = build_context(run)
    stem = f"usage-renewal-{run.pk}-{run.collected_at:%Y%m%d}"

    docx_path = _render(run, context, stem)

    if as_pdf:
        from apps.reporting.services import ReportGenerationError, convert_to_pdf

        try:
            pdf_path = convert_to_pdf(docx_path)
            return pdf_path.read_bytes(), f"{stem}.pdf", "application/pdf"
        except ReportGenerationError as exc:
            # The Word document exists and is correct; only the conversion
            # failed. Returning it beats returning an error page.
            logger.warning("PDF conversion failed for usage run %s: %s", run.pk, exc)

    return docx_path.read_bytes(), f"{stem}.docx", DOCX_TYPE


def _render(run, context: dict, stem: str) -> Path:
    template = _find_template()
    output = Path(tempfile.mkdtemp()) / f"{stem}.docx"

    if template:
        from docxtpl import DocxTemplate

        document = DocxTemplate(str(template))
        document.render(context)
        document.save(str(output))
        return output

    _render_fallback(context, output)
    return output


def _find_template() -> Path | None:
    """The branded usage template, if one has been uploaded.

    Prefers the default; falls back to the newest of that kind. Returns None
    when there is none, and the caller renders the plain fallback rather than
    failing — a provisional document beats no deliverable.
    """
    from apps.reporting.models import ReportTemplate, TemplateKind

    template = (
        ReportTemplate.objects.filter(kind=TemplateKind.USAGE)
        .order_by("-is_default", "-version", "-created_at")
        .first()
    )
    if not template or not template.docx_file:
        return None

    try:
        path = Path(template.docx_file.path)
    except (ValueError, NotImplementedError):
        # Remote storage backends have no local path. Not an error worth
        # failing the download over.
        logger.warning("Usage template %s has no local path; using fallback.", template.pk)
        return None
    return path if path.exists() else None


def _render_fallback(context: dict, output: Path) -> None:
    """A plain document, for tenants with no branded template seeded yet.

    Structured exactly like the branded version so the content is reviewable
    now and the template can be dropped in later without the text changing.
    """
    from docx import Document
    from docx.shared import Pt

    document = Document()

    document.add_heading(f"{context['customer_name']} — Microsoft 365 licence position", 0)
    subtitle = document.add_paragraph(
        f"Collected {context['collected_at']} · {context['period']} activity window"
    )
    subtitle.runs[0].font.size = Pt(10)

    if context["names_concealed"]:
        warning = document.add_paragraph()
        run_text = warning.add_run(
            "This tenant conceals user names in usage reports. The totals below are "
            "valid; the per-user detail cannot be attributed to named staff."
        )
        run_text.bold = True

    document.add_heading("Position", level=1)
    for label, value in (
        ("Licensed users", context["licensed_users"]),
        ("Active in window", context["active_users"]),
        ("Utilisation", f"{context['utilisation_pct']}%"),
        ("Reclaimable seats", context["reclaimable_seats"]),
        ("Purchased but never assigned", context["unassigned_seats"]),
        ("Dormant but protected", context["blocked_seats"]),
        (
            "Estimated annual saving",
            f"{context['currency']} {context['estimated_annual_saving']}"
            if context["is_priced"]
            else context["estimated_annual_saving"],
        ),
    ):
        document.add_paragraph(f"{label}: {value}", style="List Bullet")

    if context["sku_rows"]:
        document.add_heading("Licence position by product", level=1)
        table = document.add_table(rows=1, cols=6)
        table.style = "Light Grid Accent 1"
        for index, heading in enumerate(
            ["Product", "Purchased", "Assigned", "Active", "Reclaimable", "Annual saving"]
        ):
            table.rows[0].cells[index].text = heading
        for sku in context["sku_rows"]:
            cells = table.add_row().cells
            cells[0].text = str(sku["product"])
            cells[1].text = str(sku["purchased"])
            cells[2].text = str(sku["assigned"])
            cells[3].text = str(sku["active"])
            cells[4].text = str(sku["reclaimable"])
            cells[5].text = str(sku["annual_saving"])

    if context["candidate_rows"]:
        document.add_heading("Reclaim candidates", level=1)
        document.add_paragraph(
            f"{len(context['candidate_rows'])} seats show no activity for "
            f"{context['dormant_threshold_days']} or more days and carry no hold or "
            f"other blocking condition. Verify each with the customer before removing "
            f"a licence."
        )
        table = document.add_table(rows=1, cols=5)
        table.style = "Light Grid Accent 1"
        for index, heading in enumerate(
            ["User", "Name", "Department", "Reason", "Days inactive"]
        ):
            table.rows[0].cells[index].text = heading
        # The full list lives in the workbook; a 400-row table in a Word
        # document is unreadable and nobody acts from it.
        for row in context["candidate_rows"][:50]:
            cells = table.add_row().cells
            cells[0].text = str(row["upn"])
            cells[1].text = str(row["name"])
            cells[2].text = str(row["department"])
            cells[3].text = str(row["reason"])
            cells[4].text = str(row["days_inactive"])

        if len(context["candidate_rows"]) > 50:
            document.add_paragraph(
                f"The remaining {len(context['candidate_rows']) - 50} candidates are "
                f"listed in the accompanying workbook."
            )

    if context["blocked_rows"]:
        document.add_heading("Dormant but excluded from reclaim", level=1)
        document.add_paragraph(
            "These seats are inactive but must not be removed. Listed so the figures "
            "above reconcile."
        )
        table = document.add_table(rows=1, cols=3)
        table.style = "Light Grid Accent 1"
        for index, heading in enumerate(["User", "Name", "Excluded because"]):
            table.rows[0].cells[index].text = heading
        for row in context["blocked_rows"][:50]:
            cells = table.add_row().cells
            cells[0].text = str(row["upn"])
            cells[1].text = str(row["name"])
            cells[2].text = str(row["reason"])

    if context["has_coverage_gaps"]:
        document.add_heading("What was not assessed", level=1)
        for note in context["coverage_notes"]:
            document.add_paragraph(
                f"{note['collector']} ({note['status']}): {note['impact']}",
                style="List Bullet",
            )

    document.add_heading("Method", level=1)
    for paragraph in context["methodology"].split("\n\n"):
        document.add_paragraph(paragraph)

    document.save(str(output))
