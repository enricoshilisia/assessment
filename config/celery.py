"""Celery application. BUILD_PLAN §3, §9 Phase 0."""

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("cps_assess")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@app.task(bind=True, name="config.debug_task")
def debug_task(self):
    """Trivial task proving the broker and worker are wired (Phase 0 exit criteria)."""
    return {"task_id": self.request.id, "status": "ok"}


app.conf.beat_schedule = {
    # Raw collector responses are retained for a window, then purged (§7).
    "purge-raw-payloads": {
        "task": "apps.collectors.tasks.purge_raw_payloads",
        "schedule": crontab(hour=2, minute=0),
    },
    # Dashboard aggregates are materialised nightly, not computed live (§12).
    "refresh-portfolio-snapshot": {
        "task": "apps.analytics.tasks.refresh_portfolio_snapshot",
        "schedule": crontab(hour=3, minute=0),
    },
    # Regulations unverified for REGULATION_STALE_DAYS surface to Practice Leads (§15).
    "flag-stale-regulations": {
        "task": "apps.jurisdictions.tasks.flag_stale_regulations",
        "schedule": crontab(hour=4, minute=0, day_of_week=1),
    },
    "expire-consent-requests": {
        "task": "apps.connections.tasks.expire_consent_requests",
        "schedule": crontab(minute="*/30"),
    },
}
