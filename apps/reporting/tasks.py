import logging

from celery import shared_task

from .models import Report, ReportStatus

logger = logging.getLogger(__name__)


@shared_task
def generate_report(report_id: int) -> dict:
    """Render Word and PDF. Runs async — LibreOffice conversion is slow."""
    from .services import ReportGenerationError, generate

    report = Report.objects.select_related("engagement__customer", "template", "generated_by").get(
        pk=report_id
    )
    try:
        generate(report)
    except ReportGenerationError as exc:
        logger.error("Report %s failed to generate: %s", report.reference, exc)
        return {"report_id": report_id, "status": "failed", "error": str(exc)}

    return {
        "report_id": report_id,
        "status": report.status,
        "has_docx": bool(report.docx_file),
        "has_pdf": bool(report.pdf_file),
    }


@shared_task
def expire_shares() -> dict:
    """Housekeeping for share links past their expiry (§9 Phase 10)."""
    from django.utils import timezone

    from .models import ReportShare

    expired = ReportShare.objects.filter(revoked_at__isnull=True, expires_at__lte=timezone.now())
    count = expired.count()
    expired.update(revoked_at=timezone.now())
    return {"expired": count}


@shared_task
def notify_awaiting_approval() -> dict:
    """Internal notification: reports sitting in review (§9 Phase 10)."""
    pending = Report.objects.filter(status=ReportStatus.IN_REVIEW).select_related(
        "engagement__customer"
    )
    return {
        "count": pending.count(),
        "references": list(pending.values_list("reference", flat=True)),
    }
