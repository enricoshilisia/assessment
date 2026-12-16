"""The collector interface. BUILD_PLAN §7.

A collector's only job is to fetch a fact and emit a structured payload. It
knows nothing about scoring, severity, or which framework needs it (§2.2).
Scoring rules read the payload by key, so changing "MFA below 90% is High" to
"below 95%" is a content edit, not a deployment.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Any

from apps.core.models import AuthTier

logger = logging.getLogger(__name__)


class CollectorError(Exception):
    """A collector failed in a way that should mark the result 'error'."""


class UnauthorisedError(CollectorError):
    """The app lacks a scope or role. Reported with remediation, never as a crash."""

    def __init__(self, message: str, *, missing_scopes=None, missing_roles=None, remediation=""):
        super().__init__(message)
        self.missing_scopes = missing_scopes or []
        self.missing_roles = missing_roles or []
        self.remediation = remediation


class ThrottledError(CollectorError):
    """Rate limited after exhausting backoff. The runner records and continues."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class BaseCollector(ABC):
    key: str
    service: str
    display_name: str
    auth_tier: str = AuthTier.A
    required_scopes: list[str] = []
    required_roles: list[str] = []
    #: Canonical control codes this collector can answer, e.g. ["SOV-004"].
    answers: list[str] = []
    #: When True the run continues even if this collector fails outright.
    is_optional: bool = False
    #: The API path recorded against every finding for provenance (§1.3).
    endpoint: str = ""

    # A missing `key` is caught by @register_collector rather than here.
    # __init_subclass__ runs before ABCMeta computes __abstractmethods__, so a
    # check at that point cannot distinguish an intermediate base such as
    # GraphCollector — which legitimately has no key — from a real collector.

    # -- lifecycle ----------------------------------------------------------

    @abstractmethod
    def authenticate(self, consent) -> Any:
        """Return an authenticated client for this collector's service."""

    @abstractmethod
    def collect(self, client: Any, tenant) -> dict:
        """Fetch the fact and return a JSON-serialisable payload."""

    def health_check(self, consent) -> dict:
        """Probe reachability without collecting.

        Default implementation authenticates and reports the outcome. Collectors
        needing a cheaper probe than a full collect should override.
        """
        try:
            self.authenticate(consent)
        except UnauthorisedError as exc:
            return {
                "is_reachable": False,
                "missing_scopes": exc.missing_scopes,
                "missing_roles": exc.missing_roles,
                "remediation": exc.remediation,
                "message": str(exc),
            }
        except Exception as exc:
            return {"is_reachable": False, "message": f"{exc.__class__.__name__}: {exc}"}
        return {"is_reachable": True, "message": "Authenticated."}

    # -- runner entry point -------------------------------------------------

    def run(self, consent, tenant) -> dict:
        """Execute the collector, returning a result dict for the runner.

        Exceptions are converted to a status rather than propagated: a failed
        collector must never abort the whole run (§7). Never abort everything
        because Purview lacked a role.
        """
        from .models import ResultStatus

        started = time.perf_counter()
        result: dict[str, Any] = {
            "collector_key": self.key,
            "service": self.service,
            "auth_tier": self.auth_tier,
            "endpoint": self.endpoint,
            "payload": None,
            "error_detail": "",
        }
        try:
            client = self.authenticate(consent)
            result["payload"] = self.collect(client, tenant)
            result["status"] = ResultStatus.OK
        except UnauthorisedError as exc:
            logger.info("%s unauthorised for %s: %s", self.key, tenant, exc)
            result["status"] = ResultStatus.UNAUTHORISED
            result["error_detail"] = str(exc)
            result["remediation"] = exc.remediation
        except ThrottledError as exc:
            logger.warning("%s throttled for %s: %s", self.key, tenant, exc)
            result["status"] = ResultStatus.THROTTLED
            result["error_detail"] = str(exc)
        except NotImplementedError as exc:
            result["status"] = ResultStatus.SKIPPED
            result["error_detail"] = str(exc)
        except Exception as exc:
            logger.exception("%s failed for %s", self.key, tenant)
            result["status"] = ResultStatus.ERROR
            # Truncated: an SDK traceback can be enormous and the detail beyond
            # this point is in the application log anyway.
            result["error_detail"] = f"{exc.__class__.__name__}: {exc}"[:2000]

        result["duration_ms"] = int((time.perf_counter() - started) * 1000)
        return result

    def __repr__(self):
        return f"<{self.__class__.__name__} {self.key}>"
