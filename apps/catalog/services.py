"""Framework versioning and YAML import/export. BUILD_PLAN §9 Phase 1.

YAML matters more than it looks: frameworks in git are reviewable in a pull
request, portable between environments, and the answer to the §16 "single
maintainer, bus factor of one" risk.
"""

from __future__ import annotations

from typing import Any

import yaml
from django.db import transaction
from django.utils import timezone

from apps.core.models import Level
from apps.taxonomy.models import CanonicalControl, ControlMapping, MappingConfidence

from .models import Control, Framework, FrameworkStatus, Pillar, ScoringRule


class FrameworkImportError(Exception):
    """Raised when a YAML document does not describe a usable framework."""


# --------------------------------------------------------------------------
# Versioning
# --------------------------------------------------------------------------


@transaction.atomic
def publish_framework(framework: Framework, user) -> Framework:
    """Mark a draft published. Published versions are read-only (§2.1)."""
    if framework.status != FrameworkStatus.DRAFT:
        raise ValueError(f"{framework} is already {framework.get_status_display().lower()}.")
    if not framework.pillars.exists():
        raise ValueError("A framework with no pillars cannot be published.")
    if framework.control_count == 0:
        raise ValueError("A framework with no controls cannot be published.")

    framework.status = FrameworkStatus.PUBLISHED
    framework.published_at = timezone.now()
    framework.published_by = user
    framework.save(update_fields=["status", "published_at", "published_by", "updated_at"])
    return framework


@transaction.atomic
def clone_to_new_version(framework: Framework, new_version: str, user) -> Framework:
    """Deep-copy a framework into a fresh draft version (§9 Phase 1).

    Canonical mappings are copied too — otherwise every new version would drop
    out of the portfolio dashboard until someone remapped it by hand.
    """
    if Framework.objects.filter(slug=framework.slug, version=new_version).exists():
        raise ValueError(f"{framework.name} v{new_version} already exists.")

    clone = Framework.objects.create(
        slug=framework.slug,
        name=framework.name,
        version=new_version,
        status=FrameworkStatus.DRAFT,
        description=framework.description,
        report_disclosure=framework.report_disclosure,
        scoring_model=framework.scoring_model,
    )

    for pillar in framework.pillars.all():
        new_pillar = Pillar.objects.create(
            framework=clone,
            code=pillar.code,
            name=pillar.name,
            description=pillar.description,
            weight=pillar.weight,
            scoring_model=pillar.scoring_model,
            order=pillar.order,
        )
        for control in pillar.controls.all():
            new_control = Control.objects.create(
                pillar=new_pillar,
                code=control.code,
                name=control.name,
                intent=control.intent,
                weight=control.weight,
                evidence_source=control.evidence_source,
                collector_key=control.collector_key,
                payload_path=control.payload_path,
                derivation=control.derivation,
                assertion_prompt=control.assertion_prompt,
                remediation=control.remediation,
                reference_url=control.reference_url,
                external_reference=control.external_reference,
                user_impact=control.user_impact,
                implementation_cost=control.implementation_cost,
                minimum_licence=control.minimum_licence,
                licence_service_plans=control.licence_service_plans,
                order=control.order,
            )
            ScoringRule.objects.bulk_create(
                [
                    ScoringRule(
                        control=new_control,
                        expression=rule.expression,
                        score=rule.score,
                        severity=rule.severity,
                        finding_text=rule.finding_text,
                        recommendation=rule.recommendation,
                        outcome=rule.outcome,
                        order=rule.order,
                    )
                    for rule in control.scoring_rules.all()
                ]
            )
            ControlMapping.objects.bulk_create(
                [
                    ControlMapping(
                        canonical=mapping.canonical,
                        control=new_control,
                        confidence=mapping.confidence,
                        note=mapping.note,
                    )
                    for mapping in control.canonical_mappings.all()
                ]
            )
    return clone


# --------------------------------------------------------------------------
# YAML export
# --------------------------------------------------------------------------


def export_framework(framework: Framework) -> str:
    """Serialise a framework to YAML, round-trippable through ``import_framework``."""
    # Choice fields hold TextChoices members when set from a default rather than
    # loaded from the database, and SafeDumper cannot represent those. Coercing
    # to str keeps the YAML plain and the round-trip lossless.
    document: dict[str, Any] = {
        "framework": {
            "slug": framework.slug,
            "name": framework.name,
            "version": framework.version,
            "scoring_model": str(framework.scoring_model),
            "description": framework.description,
            **(
                {"report_disclosure": framework.report_disclosure}
                if framework.report_disclosure
                else {}
            ),
        },
        "pillars": [],
    }

    pillars = framework.pillars.prefetch_related(
        "controls__scoring_rules", "controls__canonical_mappings__canonical"
    )
    for pillar in pillars:
        pillar_doc: dict[str, Any] = {
            "code": pillar.code,
            "name": pillar.name,
            "description": pillar.description,
            "weight": float(pillar.weight),
            "order": pillar.order,
            "controls": [],
        }
        if pillar.scoring_model:
            pillar_doc["scoring_model"] = str(pillar.scoring_model)

        for control in pillar.controls.all():
            control_doc: dict[str, Any] = {
                "code": control.code,
                "name": control.name,
                "intent": control.intent,
                "weight": float(control.weight),
                "order": control.order,
                "evidence_source": str(control.evidence_source),
            }
            for optional in (
                "collector_key",
                "payload_path",
                "derivation",
                "assertion_prompt",
                "remediation",
                "reference_url",
                "external_reference",
                "user_impact",
                "implementation_cost",
                "minimum_licence",
                "licence_service_plans",
            ):
                value = getattr(control, optional)
                if value:
                    control_doc[optional] = value

            rules = []
            for rule in control.scoring_rules.all():
                rule_doc = {
                    "expression": rule.expression,
                    "score": float(rule.score),
                    "severity": str(rule.severity),
                    "finding_text": rule.finding_text,
                    "recommendation": rule.recommendation,
                    "order": rule.order,
                }
                if rule.outcome:
                    rule_doc["outcome"] = str(rule.outcome)
                rules.append(rule_doc)
            if rules:
                control_doc["scoring_rules"] = rules

            mappings = [
                {"canonical": m.canonical.code, "confidence": str(m.confidence), "note": m.note}
                for m in control.canonical_mappings.all()
            ]
            if mappings:
                control_doc["canonical_mappings"] = mappings

            pillar_doc["controls"].append(control_doc)
        document["pillars"].append(pillar_doc)

    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=100)


# --------------------------------------------------------------------------
# YAML import
# --------------------------------------------------------------------------


@transaction.atomic
def import_framework(yaml_text: str, *, overwrite: bool = False) -> Framework:
    """Create a draft framework from YAML.

    Imports always land as drafts. Publishing is a deliberate, attributed act
    (§2.1) and must not be something a file can do on its own.
    """
    try:
        document = yaml.safe_load(yaml_text)
    except yaml.YAMLError as exc:
        raise FrameworkImportError(f"Not valid YAML: {exc}") from exc

    if not isinstance(document, dict) or "framework" not in document:
        raise FrameworkImportError("Document must have a top-level 'framework' key.")

    meta = document["framework"]
    for required in ("slug", "name", "version"):
        if not meta.get(required):
            raise FrameworkImportError(f"framework.{required} is required.")

    existing = Framework.objects.filter(slug=meta["slug"], version=meta["version"]).first()
    if existing:
        if not overwrite:
            raise FrameworkImportError(
                f"{meta['name']} v{meta['version']} already exists. "
                f"Re-import with overwrite to replace it."
            )
        if existing.status == FrameworkStatus.PUBLISHED:
            raise FrameworkImportError(
                f"{existing} is published and cannot be overwritten. Import as a new version."
            )
        existing.delete()

    framework = Framework.objects.create(
        slug=meta["slug"],
        name=meta["name"],
        version=str(meta["version"]),
        description=meta.get("description", ""),
        report_disclosure=meta.get("report_disclosure", ""),
        scoring_model=meta.get("scoring_model", "weighted_percentage"),
        status=FrameworkStatus.DRAFT,
    )

    # Resolved once rather than per control — a large framework would otherwise
    # issue a query per mapping.
    canonical_by_code = {c.code: c for c in CanonicalControl.objects.all()}
    unknown_canonicals: set[str] = set()

    for pillar_index, pillar_doc in enumerate(document.get("pillars", [])):
        pillar = Pillar.objects.create(
            framework=framework,
            code=pillar_doc["code"],
            name=pillar_doc["name"],
            description=pillar_doc.get("description", ""),
            weight=pillar_doc.get("weight", 1.0),
            scoring_model=pillar_doc.get("scoring_model", ""),
            order=pillar_doc.get("order", pillar_index),
        )

        for control_index, control_doc in enumerate(pillar_doc.get("controls", [])):
            _validate_control_doc(control_doc)
            control = Control.objects.create(
                pillar=pillar,
                code=control_doc["code"],
                name=control_doc["name"],
                intent=control_doc.get("intent", ""),
                weight=control_doc.get("weight", 1.0),
                evidence_source=control_doc.get("evidence_source", "collector"),
                collector_key=control_doc.get("collector_key", ""),
                payload_path=control_doc.get("payload_path", ""),
                derivation=control_doc.get("derivation", ""),
                assertion_prompt=control_doc.get("assertion_prompt", ""),
                remediation=control_doc.get("remediation", ""),
                reference_url=control_doc.get("reference_url", ""),
                external_reference=control_doc.get("external_reference", ""),
                user_impact=control_doc.get("user_impact", ""),
                implementation_cost=control_doc.get("implementation_cost", ""),
                minimum_licence=control_doc.get("minimum_licence", ""),
                licence_service_plans=_plans(control_doc.get("licence_service_plans", "")),
                order=control_doc.get("order", control_index),
            )

            ScoringRule.objects.bulk_create(
                [
                    ScoringRule(
                        control=control,
                        expression=rule["expression"],
                        score=rule["score"],
                        severity=rule["severity"],
                        finding_text=rule.get("finding_text", ""),
                        recommendation=rule.get("recommendation", ""),
                        outcome=rule.get("outcome", ""),
                        order=rule.get("order", index),
                    )
                    for index, rule in enumerate(control_doc.get("scoring_rules", []))
                ]
            )

            for mapping in control_doc.get("canonical_mappings", []):
                canonical = canonical_by_code.get(mapping["canonical"])
                if canonical is None:
                    # Recorded and reported rather than failing the whole import —
                    # a framework usually arrives before its new canonical entries.
                    unknown_canonicals.add(mapping["canonical"])
                    continue
                ControlMapping.objects.create(
                    canonical=canonical,
                    control=control,
                    confidence=mapping.get("confidence", MappingConfidence.EXACT),
                    note=mapping.get("note", ""),
                )

    if unknown_canonicals:
        framework.description = (
            f"{framework.description}\n\n"
            f"[Import warning] Unknown canonical controls, left unmapped: "
            f"{', '.join(sorted(unknown_canonicals))}"
        ).strip()
        framework.save(update_fields=["description"])

    return framework


def _validate_control_doc(control_doc: dict) -> None:
    """Refuse content the database would accept but the engine would misread."""
    code = control_doc.get("code", "?")
    levels = set(Level.values)
    for field in ("user_impact", "implementation_cost"):
        value = control_doc.get(field, "")
        if value and value not in levels:
            raise FrameworkImportError(
                f"{code}: {field} must be one of {sorted(levels)}, not {value!r}."
            )
    if control_doc.get("licence_service_plans") and not control_doc.get("minimum_licence"):
        raise FrameworkImportError(
            f"{code}: licence_service_plans needs a minimum_licence label for the report."
        )
    for rule in control_doc.get("scoring_rules", []):
        if rule.get("outcome", "") not in ("", "investigate"):
            raise FrameworkImportError(
                f"{code}: rule outcome must be blank or 'investigate', not {rule['outcome']!r}."
            )


def _plans(value) -> str:
    """YAML may list service plans or give them comma-separated; store the latter."""
    if isinstance(value, (list, tuple)):
        return ",".join(str(v).strip() for v in value if str(v).strip())
    return str(value or "")
