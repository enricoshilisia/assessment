"""Start a long-running task without holding the request open.

With a broker, this is Celery's ``.delay()`` and nothing else.

Without one — local development on Windows, where Redis is not installed —
eager mode used to run the task inside the request. A collection run or a
health check takes minutes, so the browser waited, and a tunnel (ngrok) gave up
with a gateway error even though the work completed. Here the same task runs on
a background thread instead: the request returns at once and the progress
panels poll the run as they would with a real worker.

Development only. A thread dies with the server process, so nothing that must
survive a restart may rely on this; production always has a broker.
"""

from __future__ import annotations

import logging
import threading

from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger(__name__)


def dispatch(task, *args, **kwargs) -> None:
    if not getattr(settings, "TASKS_IN_BACKGROUND_THREAD", False):
        task.delay(*args, **kwargs)
        return

    def _run():
        # A thread has its own database connection; close it either side so it
        # is never shared with, or left open by, request handling.
        close_old_connections()
        try:
            task.apply(args=args, kwargs=kwargs)
        except Exception:
            logger.exception("Background task %s failed", task.name)
        finally:
            close_old_connections()

    thread = threading.Thread(target=_run, name=f"task-{task.name}", daemon=False)
    thread.start()
    logger.info("Started %s in a background thread (no broker configured).", task.name)
