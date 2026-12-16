"""Turning collector results into evidence. BUILD_PLAN §2.4.

One collection produces evidence for every canonical control the collected data
can answer. Collect once, score many times.
"""

from __future__ import annotations

import logging

from django.db import transaction

from apps.collectors.registry import get_collector
from apps.core.models import EvidenceSource
from apps.taxonomy.models import CanonicalControl

from .models import Evidence

logger = logging.getLogger(__name__)


@transaction.atomic
def materialise_evidence(run) -> list[Evidence]:
    """Write Evidence rows for every canonical control this run can answer.

    Prior evidence for the same tenant and canonical control is superseded
    rather than deleted, so a reassessment diff remains possible (§10 Phase 10).
    """
    from apps.collectors.models import ResultStatus

    canonical_by_code = {c.code: c for c in CanonicalControl.objects.all()}
    created: list[Evidence] = []

    for result in run.results.filter(status=ResultStatus.OK).exclude(payload=None):
        try:
            collector = get_collector(result.collector_key)
        except KeyError:
            # A result from a collector since removed from the codebase. The
            # data is still on record; it simply cannot be mapped any more.
            logger.warning("No collector registered for result key %s", result.collector_key)
            continue

        for code in collector.answers:
            canonical = canonical_by_code.get(code)
            if canonical is None:
                logger.info(
                    "Collector %s claims canonical %s, which is not in the taxonomy.",
                    collector.key,
                    code,
                )
                continue

            Evidence.objects.filter(
                tenant=run.tenant,
                canonical_control=canonical,
                source=EvidenceSource.COLLECTOR,
                is_current=True,
            ).update(is_current=False)

            created.append(
                Evidence.objects.create(
                    tenant=run.tenant,
                    canonical_control=canonical,
                    source=EvidenceSource.COLLECTOR,
                    collector_result=result,
                    payload=result.payload,
                    endpoint=result.endpoint or collector.endpoint,
                    collected_at=result.collected_at,
                    is_current=True,
                )
            )

    logger.info("Run %s materialised %d evidence records.", run.pk, len(created))
    return created


@transaction.atomic
def record_assertion(assertion) -> Evidence:
    """Mirror a consultant assertion into evidence so scoring treats both alike."""
    tenant = assertion.engagement.assessments.first()
    tenant = tenant.tenant if tenant else None
    if tenant is None:
        raise ValueError(
            "The engagement has no assessment yet, so there is no tenant to attach "
            "this assertion to."
        )

    if assertion.canonical_control:
        Evidence.objects.filter(
            tenant=tenant,
            canonical_control=assertion.canonical_control,
            source=EvidenceSource.ASSERTION,
            is_current=True,
        ).update(is_current=False)

    return Evidence.objects.create(
        tenant=tenant,
        canonical_control=assertion.canonical_control,
        source=EvidenceSource.ASSERTION,
        payload=assertion.to_payload(),
        stated_by=assertion.stated_by,
        collected_at=assertion.updated_at,
        is_current=True,
    )


def current_payloads(tenant) -> dict[str, dict]:
    """Every current collector payload for a tenant, keyed by collector key.

    Derived controls evaluate expressions across several payloads (§8), so they
    need the whole set rather than one record.
    """
    payloads: dict[str, dict] = {}
    evidence = (
        Evidence.objects.filter(tenant=tenant, is_current=True)
        .select_related("collector_result")
        .order_by("collected_at")
    )
    for record in evidence:
        if record.collector_result:
            payloads[record.collector_result.collector_key] = record.payload
    return payloads
