"""Regulatory content maintenance. BUILD_PLAN §15."""

import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import Regulation

logger = logging.getLogger(__name__)


@shared_task
def flag_stale_regulations() -> dict:
    """Surface regulations unverified beyond the review window.

    Reports citing stale regulations carry an internal warning before approval
    (§15). This task produces the list; the scoring engine annotates individual
    findings at the point the citation is used.
    """
    cutoff = timezone.now().date() - timedelta(days=settings.REGULATION_STALE_DAYS)
    stale = (
        Regulation.objects.filter(superseded_by__isnull=True)
        .filter(Q(last_verified__lt=cutoff) | Q(last_verified__isnull=True))
        .select_related("country")
    )

    entries = [
        {
            "id": regulation.pk,
            "country": regulation.country.iso2,
            "short_name": regulation.short_name,
            "last_verified": (
                regulation.last_verified.isoformat() if regulation.last_verified else None
            ),
            "days": regulation.days_since_verified,
        }
        for regulation in stale
    ]
    if entries:
        logger.warning(
            "%d regulation(s) unverified for more than %d days: %s",
            len(entries),
            settings.REGULATION_STALE_DAYS,
            ", ".join(e["short_name"] for e in entries),
        )
    return {"stale_count": len(entries), "regulations": entries}
