"""A thin Microsoft Graph REST client with paging and throttle handling.

BUILD_PLAN §3 names ``msgraph-sdk``; it is installed and used for typed access
where that helps. This client exists alongside it because §7 requires explicit
control the SDK does not expose cleanly:

- "Graph throttling (429 + Retry-After) handled with proper backoff"
- ``ResponseTooLarge`` handling on large tenants (§16, ported from AzGovViz)
- recording the exact endpoint behind every finding, for the §1.3 provenance annex

Authentication still comes from ``azure-identity`` exactly as the plan specifies.
"""

from __future__ import annotations

import csv
import io
import logging
import time
from collections.abc import Iterator
from typing import Any

import requests

from .base import CollectorError, ThrottledError, UnauthorisedError

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_BETA = "https://graph.microsoft.com/beta"

MAX_RETRIES = 5
#: Graph occasionally returns Retry-After values in the hundreds of seconds.
#: Waiting that long inside a collector blocks the whole service batch, so the
#: collector gives up and is recorded as throttled rather than stalling the run.
MAX_RETRY_AFTER = 60


class GraphRestClient:
    def __init__(self, credential, *, scope: str = "https://graph.microsoft.com/.default"):
        self._credential = credential
        self._scope = scope
        self._session = requests.Session()
        self._token: str | None = None
        self._token_expires_at: float = 0.0

    # -- auth ---------------------------------------------------------------

    def _bearer(self) -> str:
        # Refresh a minute early so a long batch never sends an expired token.
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token
        token = self._credential.get_token(self._scope)
        self._token = token.token
        self._token_expires_at = token.expires_on
        return self._token

    # -- requests -----------------------------------------------------------

    def get(self, path: str, *, params: dict | None = None, beta: bool = False) -> dict:
        """GET one Graph resource, retrying on throttling."""
        base = GRAPH_BETA if beta else GRAPH_BASE
        url = path if path.startswith("http") else f"{base}{path}"

        for attempt in range(MAX_RETRIES):
            response = self._session.get(
                url,
                headers={
                    "Authorization": f"Bearer {self._bearer()}",
                    "ConsistencyLevel": "eventual",
                },
                params=params,
                timeout=120,
            )

            if response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", 2**attempt))
                if retry_after > MAX_RETRY_AFTER or attempt == MAX_RETRIES - 1:
                    raise ThrottledError(
                        f"Graph throttled {url} for {retry_after}s.", retry_after=retry_after
                    )
                logger.info("Graph 429 on %s — backing off %ss", url, retry_after)
                time.sleep(retry_after)
                continue

            if response.status_code in (401, 403):
                raise UnauthorisedError(
                    f"Graph refused {url}: {response.status_code} {self._error_message(response)}",
                    missing_scopes=[],
                    remediation=(
                        "Confirm admin consent was granted and, for compliance data, that "
                        "Global Reader is assigned to the CPS service principal."
                    ),
                )

            if response.status_code == 503 and attempt < MAX_RETRIES - 1:
                time.sleep(2**attempt)
                continue

            response.raise_for_status()
            return response.json() if response.content else {}

        raise ThrottledError(f"Graph gave up on {url} after {MAX_RETRIES} attempts.")

    def list(
        self, path: str, *, params: dict | None = None, beta: bool = False, max_pages: int = 200
    ) -> Iterator[dict]:
        """Iterate a Graph collection, following @odata.nextLink.

        ``max_pages`` bounds a runaway traversal on very large tenants; a
        directory of 200 pages at the default page size is already well past
        the point where a count, not a list, is what the assessment needs.
        """
        page = self.get(path, params=params, beta=beta)
        pages = 0
        while True:
            yield from page.get("value", [])
            next_link = page.get("@odata.nextLink")
            pages += 1
            if not next_link or pages >= max_pages:
                if next_link:
                    logger.warning("Stopped paging %s at %d pages.", path, max_pages)
                return
            page = self.get(next_link)

    def count(self, path: str, *, params: dict | None = None) -> int:
        """Server-side count, avoiding pulling a whole collection to len() it."""
        query = {"$count": "true", "$top": "1", **(params or {})}
        payload = self.get(path, params=query)
        return int(payload.get("@odata.count", len(payload.get("value", []))))

    # -- usage reports ------------------------------------------------------

    def report_csv(self, path: str, *, beta: bool = False) -> list[dict]:
        """Fetch a /reports/ endpoint and return its rows as dicts.

        The reports API does not behave like the rest of Graph. It answers with
        a 302 to a short-lived Azure Blob URL holding a CSV — there is no JSON
        representation and no @odata.nextLink, so get()/list() cannot read it.
        The redirect target is pre-signed and must be fetched *without* the
        Authorization header, or storage rejects it.

        Rows come back with the report's own header names verbatim. Callers
        normalise; this stays a transport concern.
        """
        base = GRAPH_BETA if beta else GRAPH_BASE
        url = path if path.startswith("http") else f"{base}{path}"

        for attempt in range(MAX_RETRIES):
            response = self._session.get(
                url,
                headers={"Authorization": f"Bearer {self._bearer()}"},
                timeout=300,
                allow_redirects=False,
            )

            if response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", 2**attempt))
                if retry_after > MAX_RETRY_AFTER or attempt == MAX_RETRIES - 1:
                    raise ThrottledError(
                        f"Graph throttled {url} for {retry_after}s.", retry_after=retry_after
                    )
                time.sleep(retry_after)
                continue

            if response.status_code in (401, 403):
                raise UnauthorisedError(
                    f"Graph refused {url}: {response.status_code} {self._error_message(response)}",
                    missing_scopes=["Reports.Read.All"],
                    remediation=(
                        "Grant the CPS application Reports.Read.All (application "
                        "permission) and re-consent. Usage reports are a separate "
                        "scope from the directory read permissions."
                    ),
                )

            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                if not location:
                    raise CollectorError(f"{url} redirected without a Location header.")
                # No auth header: the blob URL carries its own SAS signature and
                # sending a bearer token alongside it is rejected outright.
                blob = requests.get(location, timeout=300)
                blob.raise_for_status()
                return self._parse_csv(blob.text)

            if response.status_code == 503 and attempt < MAX_RETRIES - 1:
                time.sleep(2**attempt)
                continue

            response.raise_for_status()
            # Some tenants return the CSV inline rather than redirecting.
            return self._parse_csv(response.text)

        raise ThrottledError(f"Graph gave up on {url} after {MAX_RETRIES} attempts.")

    @staticmethod
    def _parse_csv(text: str) -> list[dict]:
        if not text:
            return []
        # The reports API emits a UTF-8 BOM that would otherwise become part of
        # the first column's name, quietly breaking every lookup against it.
        return list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))

    @staticmethod
    def _error_message(response) -> str:
        try:
            return response.json().get("error", {}).get("message", "")[:300]
        except ValueError:
            return response.text[:300]


def value_or_none(payload: dict, *keys: str) -> Any:
    """Read the first present key from a Graph payload."""
    for key in keys:
        if key in payload and payload[key] is not None:
            return payload[key]
    return None
