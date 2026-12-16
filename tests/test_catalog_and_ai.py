"""Framework versioning, YAML round-trip, ALZ detection and AI grounding checks."""

import pytest

from apps.ai.providers import find_unverified_numbers, get_provider
from apps.catalog.models import FrameworkStatus
from apps.catalog.services import (
    FrameworkImportError,
    clone_to_new_version,
    export_framework,
    import_framework,
    publish_framework,
)
from apps.collectors.azure.alz.detector import classify, detect_topology
from apps.collectors.azure.reference import crosses_border, paired_region

# --------------------------------------------------------------------------
# Framework versioning — BUILD_PLAN §2.1
# --------------------------------------------------------------------------


def test_published_framework_is_not_editable(framework):
    assert framework.is_editable is False


def test_publishing_requires_controls(db, kenya):
    from apps.catalog.models import Framework

    empty = Framework.objects.create(slug="empty", name="Empty", version="1.0")
    with pytest.raises(ValueError, match="no pillars"):
        publish_framework(empty, None)


def test_clone_creates_a_draft_with_mappings_intact(framework, admin_user):
    clone = clone_to_new_version(framework, "2.0", admin_user)

    assert clone.status == FrameworkStatus.DRAFT
    assert clone.version == "2.0"
    assert clone.control_count == framework.control_count
    # Without copied mappings a new version would drop off the dashboard.
    assert clone.unmapped_control_count == 0


def test_clone_refuses_a_duplicate_version(framework, admin_user):
    clone_to_new_version(framework, "2.0", admin_user)
    with pytest.raises(ValueError, match="already exists"):
        clone_to_new_version(framework, "2.0", admin_user)


def test_yaml_round_trip_preserves_the_framework(framework, canonical_control):
    import yaml

    exported = export_framework(framework)
    # Re-import under a new version so the round-trip does not collide with the
    # published original, which import_framework rightly refuses to overwrite.
    document = yaml.safe_load(exported)
    document["framework"]["version"] = "3.0"
    reimported = import_framework(yaml.safe_dump(document))

    assert reimported.control_count == framework.control_count
    assert reimported.status == FrameworkStatus.DRAFT  # imports never auto-publish

    control = reimported.pillars.first().controls.first()
    assert control.collector_key == "entra.mfa_coverage"
    assert control.scoring_rules.count() == 1


def test_import_rejects_a_document_without_a_framework_key(db):
    with pytest.raises(FrameworkImportError, match="top-level 'framework' key"):
        import_framework("pillars: []")


def test_import_rejects_invalid_yaml(db):
    with pytest.raises(FrameworkImportError, match="Not valid YAML"):
        import_framework("framework: [unclosed")


# --------------------------------------------------------------------------
# Azure region reference — BUILD_PLAN §6.3
# --------------------------------------------------------------------------


def test_south_african_pair_stays_in_country():
    assert paired_region("southafricanorth") == "southafricawest"
    assert crosses_border("southafricanorth", "southafricawest") is False


def test_brazil_pair_leaves_the_country():
    assert crosses_border("brazilsouth", paired_region("brazilsouth")) is True


def test_unknown_region_is_not_reported_as_a_breach():
    """A new Azure region must not be reported to a client as cross-border."""
    assert crosses_border("marsnorth1", "southafricanorth") is False


# --------------------------------------------------------------------------
# Landing zone detection — BUILD_PLAN §7.1
# --------------------------------------------------------------------------


def _groups(*names):
    return {"groups": [{"name": n, "display_name": n} for n in names], "max_depth": 3}


def test_topology_recognises_a_renamed_intermediate_root():
    """Most customers rename the root, so matching is on the children."""
    payload = _groups(
        "kenchic",
        "kenchic-platform",
        "kenchic-management",
        "kenchic-connectivity",
        "kenchic-identity",
        "kenchic-landingzones",
        "kenchic-corp",
        "kenchic-online",
    )
    result = detect_topology(payload)

    assert result["score"] > 0.8
    assert "platform" in result["matched_slots"]
    assert "corp" in result["matched_slots"]


def test_flat_tenant_scores_low():
    result = detect_topology({"groups": [{"name": "Tenant Root Group"}], "max_depth": 0})
    assert result["score"] < 0.2


def test_alz_shape_with_drifted_policy_is_classified_partial():
    """ "Not fully ALZ" must not be conflated with "not ALZ"."""
    topology = {"score": 0.9, "mg_depth": 3, "matched_slots": {}}
    policy = {"score": 0.2, "missing": ["Deny-Public-IP"], "present": []}
    connectivity = {"score": 1.0, "topology": "hub_spoke"}
    provenance = {"score": 1.0, "deployment_method": "terraform"}

    pattern, confidence = classify(topology, policy, connectivity, provenance)

    assert pattern == "alz_partial"
    assert 0 < confidence <= 1


def test_structured_custom_estate_is_not_graded_as_alz():
    """A sound partner-designed estate is 'custom_structured', not a failure."""
    topology = {"score": 0.5, "mg_depth": 3, "matched_slots": {}}
    policy = {"score": 0.1, "missing": [], "present": []}
    connectivity = {"score": 1.0, "topology": "hub_spoke"}
    provenance = {"score": 0.0, "deployment_method": "unknown"}

    pattern, _ = classify(topology, policy, connectivity, provenance)
    assert pattern == "custom_structured"


# --------------------------------------------------------------------------
# AI grounding — BUILD_PLAN §11
# --------------------------------------------------------------------------


def test_null_provider_produces_prose_without_an_api_call():
    provider = get_provider("null")
    output = provider.generate(
        "",
        {"customer_name": "Kenchic", "findings": [], "control_count": 12, "pillar_count": 3},
        500,
    )

    assert "Kenchic" in output
    assert "consultant should replace it" in output


def test_unverified_numbers_are_flagged():
    """The failure mode is confident, plausible, wrong figures."""
    context = {"coverage_pct": 39, "total_users": 250}
    output = "Coverage stands at 39%, and 847 users remain exposed."

    flagged = find_unverified_numbers(output, context)

    assert "847" in flagged
    assert "39" not in flagged


def test_small_numbers_are_not_flagged_as_noise():
    flagged = find_unverified_numbers("There are three pillars and 2 domains.", {})
    assert flagged == []


def test_unknown_provider_falls_back_to_null():
    assert get_provider("does-not-exist").name == "null"
