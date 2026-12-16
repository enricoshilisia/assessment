"""Four-stage landing zone detection. BUILD_PLAN §7.1.

Each stage raises or lowers confidence rather than returning a binary verdict.

Critical scoring principle, restated here because it is the easiest thing in the
whole product to get wrong: **"not ALZ" is not "bad."** Many well-run estates use
a partner's own reference architecture, or a deliberately simpler design
appropriate to their size. The framework assesses conformance to the pattern
DETECTED, not conformance to Microsoft's template. Grading a sound custom estate
as non-compliant because it does not match ALZ is a credibility failure — and a
particularly costly one if the partner who designed it is in the room.
"""

from __future__ import annotations

import logging
import re

from .reference import (
    ALZ_CORE_ASSIGNMENTS,
    DEPLOYMENT_SIGNATURES,
    SLOT_KEYWORDS,
)

logger = logging.getLogger(__name__)

#: Weight of each stage in the combined confidence score. Stage 2 dominates
#: because a policy set diff is the strongest signal available (§7.1).
STAGE_WEIGHTS = {"topology": 0.30, "policy": 0.40, "connectivity": 0.15, "provenance": 0.15}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _matches_slot(name: str, slot: str) -> bool:
    slug = _slug(name)
    return any(_slug(keyword) in slug for keyword in SLOT_KEYWORDS[slot])


# --------------------------------------------------------------------------
# Stage 1 — management group topology
# --------------------------------------------------------------------------


def detect_topology(mg_payload: dict) -> dict:
    """Score the tree structurally: depth, branching and child naming.

    Deliberately not exact string equality — most customers rename the
    intermediate root to their own company name. AzGovViz exposes
    ``-ALZManagementGroupsIds`` so the operator can map a deviating structure by
    hand; inferring that mapping from topology instead is a genuine improvement
    over the reference tool (§7.1).
    """
    groups = mg_payload.get("groups") or []
    if not groups:
        return {"score": 0.0, "matched_slots": {}, "reason": "No management groups readable."}

    matched: dict[str, str] = {}
    for slot in SLOT_KEYWORDS:
        for group in groups:
            label = group.get("display_name") or group.get("name") or ""
            if _matches_slot(label, slot):
                matched[slot] = group.get("name")
                break

    # Platform and Landing Zones are the load-bearing slots; Sandbox and
    # Decommissioned are commonly omitted even in genuine ALZ deployments.
    core_present = sum(1 for slot in ("platform", "landingzones") if slot in matched)
    platform_children = sum(
        1 for slot in ("management", "connectivity", "identity") if slot in matched
    )
    lz_children = sum(1 for slot in ("corp", "online") if slot in matched)
    optional = sum(1 for slot in ("sandbox", "decommissioned") if slot in matched)

    score = (
        (core_present / 2) * 0.45
        + (platform_children / 3) * 0.30
        + (lz_children / 2) * 0.15
        + (optional / 2) * 0.10
    )

    depth = mg_payload.get("max_depth", 0)
    # A flat tenant with one or two levels cannot be ALZ regardless of naming.
    if depth < 2:
        score *= 0.3

    return {
        "score": round(score, 3),
        "matched_slots": matched,
        "mg_depth": depth,
        "management_group_count": mg_payload.get("management_group_count", 0),
        "reason": (
            f"Matched {len(matched)} of {len(SLOT_KEYWORDS)} archetype slots at depth {depth}."
        ),
    }


# --------------------------------------------------------------------------
# Stage 2 — policy set diff
# --------------------------------------------------------------------------


def detect_policy_conformance(policy_payload: dict, library: dict | None = None) -> dict:
    """Diff assigned policy against the published ALZ library.

    The strongest signal available: whether it is ALZ, approximately which
    version, which assignments are missing, and how far the estate has drifted.
    """
    assignments = policy_payload.get("assignments") or []
    assigned_names = {
        _slug(a.get("policy_definition_name") or a.get("name") or "") for a in assignments
    }

    expected = (library or {}).get("assignments") or ALZ_CORE_ASSIGNMENTS
    library_version = (library or {}).get("version", "offline-fallback")

    present, missing = [], []
    for expected_name in expected:
        if _slug(expected_name) in assigned_names or any(
            _slug(expected_name) in name for name in assigned_names if name
        ):
            present.append(expected_name)
        else:
            missing.append(expected_name)

    score = len(present) / len(expected) if expected else 0.0

    # Assignments beyond the ALZ set are not drift in the negative sense — they
    # are usually the customer's own additions and should not lower confidence.
    extra = len(assignments) - len(present)

    return {
        "score": round(score, 3),
        "library_version": library_version,
        "expected_count": len(expected),
        "present": present,
        "missing": missing,
        "extra_assignment_count": max(extra, 0),
        "reason": f"{len(present)} of {len(expected)} ALZ core assignments present.",
    }


# --------------------------------------------------------------------------
# Stage 3 — connectivity variant
# --------------------------------------------------------------------------


def detect_connectivity(network_payload: dict) -> dict:
    """Hub-spoke versus Virtual WAN versus neither.

    ALZ supports both topologies; identifying which one narrows remediation
    advice considerably.
    """
    vwan_hubs = network_payload.get("vwan_hub_count", 0)
    firewalls = network_payload.get("firewall_count", 0)
    peerings = network_payload.get("peering_count", 0)
    vnets = network_payload.get("vnet_count", 0)

    if vwan_hubs > 0:
        return {
            "score": 1.0,
            "topology": "vwan",
            "reason": f"{vwan_hubs} Virtual WAN hub(s) present.",
        }
    if firewalls > 0 and peerings >= 2:
        return {
            "score": 1.0,
            "topology": "hub_spoke",
            "reason": f"Azure Firewall with {peerings} peerings — hub-and-spoke.",
        }
    if peerings >= 2:
        return {
            "score": 0.6,
            "topology": "hub_spoke",
            "reason": f"{peerings} peerings but no Azure Firewall — hub-spoke without "
            f"a central inspection point.",
        }
    if vnets <= 1:
        return {"score": 0.0, "topology": "flat", "reason": "Single or no virtual network."}
    return {
        "score": 0.2,
        "topology": "flat",
        "reason": f"{vnets} unpeered virtual networks — no hub topology.",
    }


# --------------------------------------------------------------------------
# Stage 4 — deployment provenance
# --------------------------------------------------------------------------


def detect_provenance(provenance_payload: dict) -> dict:
    """Distinguish the Terraform, Bicep and portal accelerator paths."""
    haystack = " ".join(
        [
            *(provenance_payload.get("deployment_names") or []),
            *(provenance_payload.get("tag_values") or []),
            *(provenance_payload.get("template_uris") or []),
        ]
    ).lower()

    for method, signatures in DEPLOYMENT_SIGNATURES.items():
        if any(signature in haystack for signature in signatures):
            return {
                "score": 1.0,
                "deployment_method": method,
                "reason": f"Signature match for {method} in deployment history.",
            }

    if provenance_payload.get("deployment_count", 0) > 0:
        return {
            "score": 0.3,
            "deployment_method": "unknown",
            "reason": "MG-scope deployments present but no recognised signature.",
        }
    return {
        "score": 0.0,
        "deployment_method": "unknown",
        "reason": "No management-group-scope deployment history readable.",
    }


# --------------------------------------------------------------------------
# Combination
# --------------------------------------------------------------------------


def classify(topology, policy, connectivity, provenance) -> tuple[str, float]:
    """Combine the four stages into a pattern and a confidence."""
    confidence = (
        topology["score"] * STAGE_WEIGHTS["topology"]
        + policy["score"] * STAGE_WEIGHTS["policy"]
        + connectivity["score"] * STAGE_WEIGHTS["connectivity"]
        + provenance["score"] * STAGE_WEIGHTS["provenance"]
    )

    structural = topology["score"]
    policy_score = policy["score"]

    if structural >= 0.7 and policy_score >= 0.6:
        pattern = "alz"
    elif structural >= 0.7 and policy_score < 0.6:
        # The shape is ALZ but the policy set has drifted or was never completed.
        pattern = "alz_partial"
    elif structural >= 0.4:
        pattern = "custom_structured"
    elif topology.get("mg_depth", 0) <= 1:
        pattern = "flat"
    elif structural > 0:
        pattern = "custom_structured"
    else:
        pattern = "unknown"

    return pattern, round(min(confidence, 1.0), 2)


def detect(run, *, mg_payload, policy_payload, network_payload, provenance_payload, library=None):
    """Run all four stages and persist a LandingZonePattern."""
    from apps.collectors.models import LandingZonePattern

    topology = detect_topology(mg_payload or {})
    policy = detect_policy_conformance(policy_payload or {}, library)
    connectivity = detect_connectivity(network_payload or {})
    provenance = detect_provenance(provenance_payload or {})

    pattern, confidence = classify(topology, policy, connectivity, provenance)

    return LandingZonePattern.objects.create(
        run=run,
        pattern=pattern,
        confidence=confidence,
        detected_version=policy.get("library_version", ""),
        topology=connectivity.get("topology", ""),
        deployment_method=provenance.get("deployment_method", ""),
        mg_depth=topology.get("mg_depth"),
        drift_summary={
            "missing_assignments": policy.get("missing", []),
            "present_assignments": policy.get("present", []),
            "extra_assignment_count": policy.get("extra_assignment_count", 0),
            "unmatched_slots": [
                slot for slot in SLOT_KEYWORDS if slot not in topology.get("matched_slots", {})
            ],
        },
        evidence={
            "stage_1_topology": topology,
            "stage_2_policy": policy,
            "stage_3_connectivity": connectivity,
            "stage_4_provenance": provenance,
            "weights": STAGE_WEIGHTS,
        },
    )
