"""Collector registry integrity.

``autodiscover`` deliberately swallows import errors so one broken collector
module cannot take down the whole registry. That resilience hides breakage, so
these tests assert the registry is actually populated and internally consistent.
"""

import pytest

from apps.collectors.base import BaseCollector
from apps.collectors.registry import (
    all_collectors,
    autodiscover,
    collectors_answering,
    register_collector,
    registered_keys,
)
from apps.core.models import AuthTier
from apps.taxonomy.models import CanonicalControl


@pytest.fixture(scope="module", autouse=True)
def discovered():
    autodiscover()


def test_registry_is_populated():
    """A silently failed import would leave this empty."""
    assert len(all_collectors()) >= 20


def test_every_collector_declares_the_required_attributes():
    for collector in all_collectors():
        assert collector.key, f"{collector.__class__.__name__} has no key"
        assert collector.service, f"{collector.key} has no service"
        assert collector.display_name, f"{collector.key} has no display_name"
        assert collector.auth_tier in AuthTier.values, (
            f"{collector.key} declares an unknown auth tier {collector.auth_tier!r}"
        )


def test_collector_keys_are_unique():
    keys = registered_keys()
    assert len(keys) == len(set(keys))


#: Prefixes of collectors that feed the usage and licensing report rather than
#: an assessment. They intentionally answer no canonical control: a licence
#: utilisation figure is a commercial observation, and letting one move a
#: compliance score would mean a sovereignty rating changed because a customer
#: bought seats. See apps/usage/models.py.
NON_SCORING_PREFIXES = ("usage.", "mailbox.")


def _is_scoring(collector) -> bool:
    return not collector.key.startswith(NON_SCORING_PREFIXES)


def test_every_assessment_collector_answers_at_least_one_canonical_control():
    """A collector answering nothing produces evidence nothing can score."""
    for collector in all_collectors():
        if not _is_scoring(collector):
            continue
        assert collector.answers, f"{collector.key} answers no canonical control"


def test_usage_collectors_never_feed_scoring():
    """The separation is the point, so it is asserted rather than assumed.

    Adding `answers` to a usage collector would silently route commercial data
    into compliance findings — the exact coupling apps/usage exists to prevent.
    """
    leaked = [
        collector.key
        for collector in all_collectors()
        if not _is_scoring(collector) and collector.answers
    ]
    assert not leaked, (
        f"Usage collectors must not answer canonical controls: {leaked}. "
        f"Licence and activity data belongs in apps/usage, not in scoring."
    )


@pytest.mark.django_db
def test_declared_canonical_controls_exist_in_the_taxonomy():
    """Catches a typo in a collector's `answers` list.

    A collector claiming SOV-04 instead of SOV-004 fails silently at run time —
    the evidence is simply never written.
    """
    from django.core.management import call_command

    call_command("seed_taxonomy", verbosity=0)
    known = set(CanonicalControl.objects.values_list("code", flat=True))

    unknown = {
        (collector.key, code)
        for collector in all_collectors()
        for code in collector.answers
        if code not in known
    }
    assert not unknown, f"Collectors reference canonical controls that do not exist: {unknown}"


def test_collectors_answering_finds_by_canonical_code():
    matched = collectors_answering("SOV-004")
    assert any(c.key == "azure.storage_replication" for c in matched)


def test_registering_a_keyless_collector_is_refused():
    class Keyless(BaseCollector):
        service = "graph"
        display_name = "Nameless"

        def authenticate(self, consent):
            return None

        def collect(self, client, tenant):
            return {}

    with pytest.raises(TypeError, match="must define a `key`"):
        register_collector(Keyless)


def test_intermediate_bases_may_exist_without_a_key():
    """GraphCollector and AzureCollector are bases, not collectors."""
    from apps.collectors.azure.base import AzureCollector
    from apps.collectors.microsoft.base import GraphCollector

    # Importing them must not raise, and neither needs a key of its own.
    assert not getattr(GraphCollector, "key", None)
    assert not getattr(AzureCollector, "key", None)
