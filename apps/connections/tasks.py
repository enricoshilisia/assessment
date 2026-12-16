import logging

from celery import shared_task
from django.utils import timezone

from .models import ConsentRequest

logger = logging.getLogger(__name__)


@shared_task
def expire_consent_requests() -> dict:
    """Mark expired consent links used so a stale one cannot be replayed.

    The model already refuses an expired token; this closes them out explicitly
    so the UI shows a clear state rather than a link that silently fails.
    """
    expired = ConsentRequest.objects.filter(used_at__isnull=True, expires_at__lte=timezone.now())
    count = expired.count()
    expired.update(used_at=timezone.now())
    if count:
        logger.info("Closed %d expired consent request(s).", count)
    return {"expired": count}
