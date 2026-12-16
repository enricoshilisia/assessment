"""PowerShell sidecar. BUILD_PLAN §13.3.

There is no Python SDK for most of the compliance surface. Each .ps1 connects,
runs cmdlets, emits ONE JSON object to stdout, and disconnects. No formatting,
no logic — scoring stays in Python.

Before adding a collector here, verify the Graph surface first (§13.3, §16):
Microsoft has been steadily migrating Purview capability into Graph, and
wherever Graph now suffices the sidecar is unnecessary for that collector.
"""

from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from pathlib import Path

from django.conf import settings

from apps.collectors.auth import tier_b_credential
from apps.collectors.base import BaseCollector, CollectorError, UnauthorisedError
from apps.core.models import AuthTier

logger = logging.getLogger(__name__)

SCRIPT_DIR = Path(__file__).resolve().parent / "scripts"


#: One sidecar invocation serves every collector reading the same script.
#: Keyed by (script, tenant), with a TTL comfortably longer than a collection
#: run and far shorter than anything that would let stale data reach a report.
_CACHE_TTL_SECONDS = 600
_document_cache: dict[tuple[str, int], tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def _cached_document(*, script: str, tenant_id: int, loader) -> dict:
    """Return the script's output, running it at most once per tenant per TTL.

    The lock is held across the subprocess call deliberately. Collectors run
    concurrently within a service, so releasing it would let fourteen of them
    each start their own ``Connect-IPPSSession`` before the first finished —
    exactly the cost this exists to avoid.
    """
    key = (script, tenant_id)
    now = time.monotonic()

    with _cache_lock:
        cached = _document_cache.get(key)
        if cached and now - cached[0] < _CACHE_TTL_SECONDS:
            logger.debug("Reusing %s output for tenant %s", script, tenant_id)
            return cached[1]

        document = loader()
        _document_cache[key] = (time.monotonic(), document)

        # Cheap eviction: this only ever holds one entry per tenant per script.
        for stale_key, (stamp, _) in list(_document_cache.items()):
            if time.monotonic() - stamp >= _CACHE_TTL_SECONDS:
                _document_cache.pop(stale_key, None)
        return document


def clear_document_cache() -> None:
    """Drop cached sidecar output. Used by tests and by a forced re-run."""
    with _cache_lock:
        _document_cache.clear()


def _extract_json(stdout: str) -> dict | None:
    """Pull the result object out of stdout.

    The contract is one JSON object on stdout, but PowerShell modules write
    chatter there regardless of preference variables — ExchangeOnlineManagement
    emits "WARNING: Force Validate not set" on every connection. Scanning for
    the last balanced object makes the sidecar robust to any module that
    decides to say something.
    """
    if not stdout:
        return None
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        pass

    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue

    # Fall back to the span between the first '{' and the last '}', which
    # survives a JSON document that got wrapped across lines.
    start, end = stdout.find("{"), stdout.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(stdout[start : end + 1])
        except json.JSONDecodeError:
            return None
    return None


#: Modules vendored into the repository rather than installed.
#:
#: ASSESSMENT_RUNBOOK §1.3 records why: on CPS machines the Documents folder is
#: redirected into OneDrive, and module installs there either fail outright or
#: leave Files-On-Demand placeholders that will not load. Vendoring sidesteps
#: that, needs no elevation, and gives the worker container the same layout.
VENDORED_MODULES = Path(settings.BASE_DIR) / "deploy" / "psmodules"


class PowerShellCollector(BaseCollector):
    """Tier B, certificate-based app-only authentication."""

    service = "exchange_compliance"
    auth_tier = AuthTier.B
    required_roles = ["Global Reader"]
    #: Filename inside ``scripts/``.
    script: str = ""
    #: Key inside the script's JSON output that this collector reads.
    payload_key: str = ""

    def authenticate(self, consent):
        # The certificate is resolved per run and released afterwards, so there
        # is nothing to hold open here. tier_b_credential() in collect() is the
        # real authentication step.
        return consent

    @property
    def script_path(self) -> Path:
        path = SCRIPT_DIR / self.script
        if not path.exists():
            raise CollectorError(f"Sidecar script {self.script} not found at {path}.")
        return path

    def _run_script(self, tenant) -> dict:
        """Execute the script once and return its parsed JSON."""
        if not tenant.primary_domain:
            raise CollectorError(
                "This tenant has no primary domain recorded, which the Exchange "
                "connection cmdlets require. It is filled in automatically by the "
                "graph.domains collector — run a collection with Tier A available first."
            )

        with tier_b_credential() as credential:
            command = [
                settings.PWSH_BINARY,
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(self.script_path),
                "-AppId",
                settings.CPS_APP_ID,
                "-Organization",
                tenant.primary_domain,
                "-ModulePath",
                str(VENDORED_MODULES),
            ]
            if credential.kind == "thumbprint":
                command += ["-CertificateThumbprint", credential.thumbprint]
            else:
                command += ["-CertificatePath", credential.path]
                if credential.password:
                    command += ["-CertificatePassword", credential.password]

            try:
                # A hard timeout is mandatory: Connect-IPPSSession can hang for
                # a very long time unaided (§13.3).
                process = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=settings.PWSH_TIMEOUT_SECONDS,
                )
            except FileNotFoundError as exc:
                raise CollectorError(
                    f"PowerShell 7 not found at {settings.PWSH_BINARY!r}. The worker "
                    f"image must ship pwsh and ExchangeOnlineManagement."
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise CollectorError(
                    f"{self.script} exceeded {settings.PWSH_TIMEOUT_SECONDS}s and was "
                    f"killed. A hung Connect-IPPSSession is the usual cause."
                ) from exc

        stderr = (process.stderr or "")[:2000]

        # The script emits its JSON even when it fails, with the reason in
        # `errors`. Parse first and read that: PowerShell frequently writes
        # nothing useful to stderr, and "exited 1:" with an empty message is
        # the least debuggable thing this collector could report.
        document = _extract_json(process.stdout)

        if process.returncode != 0:
            detail = stderr
            if isinstance(document, dict):
                reported = "; ".join(
                    f"[{e.get('area')}] {e.get('message')}" for e in (document.get("errors") or [])
                )
                detail = reported or stderr or "no error detail returned"

            if any(
                marker in detail
                for marker in (
                    "AccessDenied",
                    "Unauthorized",
                    "403",
                    "insufficient",
                    "does not have permission",
                    "Access is denied",
                    "AADSTS",
                )
            ):
                raise UnauthorisedError(
                    f"{self.script} was refused: {detail}",
                    missing_roles=["Global Reader"],
                    remediation=(
                        "In the customer tenant: grant admin consent to the CPS "
                        "application, confirm Exchange.ManageAsApp is among its "
                        "permissions, and assign the Global Reader directory role to "
                        "its service principal (BUILD_PLAN §13.5)."
                    ),
                )
            raise CollectorError(f"{self.script} exited {process.returncode}: {detail}")

        if document is None:
            raise CollectorError(
                f"{self.script} did not emit valid JSON on stdout. "
                f"First 500 characters: {process.stdout[:500]}"
            )
        return document

    def collect(self, consent, tenant) -> dict:
        """Run the script once per tenant and hand the document to ``shape()``.

        The output is cached briefly and shared by every collector using the
        same script. Connect-IPPSSession alone takes the better part of a
        minute; without this, fourteen Purview collectors would spend twelve
        minutes re-establishing the same session to read a document that
        already contains all of their answers.

        Sharing is safe because the script is atomic: it returns every area, or
        it fails and every collector sharing it fails identically.
        """
        document = _cached_document(
            script=self.script,
            tenant_id=tenant.pk,
            loader=lambda: self._run_script(tenant),
        )
        errors = document.get("errors") or []
        if errors and not any((e.get("area") or "") == self.payload_key for e in errors):
            logger.debug("%s: script reported unrelated errors: %s", self.key, errors)
        return self.shape(document)

    def shape(self, document: dict) -> dict:
        """Reduce the script's output to this collector's payload."""
        raise NotImplementedError
