from django.db import connection
from django.http import JsonResponse


def health(request):
    """Liveness and readiness probe (BUILD_PLAN §9 Phase 11)."""
    checks = {"database": "unknown"}
    status = 200
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        checks["database"] = "ok"
    except Exception as exc:  # pragma: no cover — only on a broken deployment
        checks["database"] = f"error: {exc.__class__.__name__}"
        status = 503
    return JsonResponse(
        {"status": "ok" if status == 200 else "degraded", "checks": checks}, status=status
    )
