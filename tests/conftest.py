import pytest
from django.utils import timezone

from apps.accounts.models import Role, User
from apps.catalog.models import (
    Control,
    Framework,
    FrameworkStatus,
    Pillar,
    ScoringRule,
)
from apps.core.models import EvidenceSource, Severity
from apps.customers.models import Customer, CustomerTenant
from apps.engagements.models import Engagement
from apps.jurisdictions.models import Country
from apps.taxonomy.models import CanonicalControl, CanonicalDomain, ControlMapping


@pytest.fixture
def kenya(db):
    return Country.objects.create(iso2="KE", name="Kenya", region="East Africa", is_supported=True)


@pytest.fixture
def tanzania(db):
    return Country.objects.create(
        iso2="TZ", name="Tanzania", region="East Africa", is_supported=True
    )


@pytest.fixture
def admin_user(db):
    return User.objects.create_user(
        username="enrico",
        email="enrico@cps.co.ke",
        role=Role.PLATFORM_ADMIN,
        first_name="Enrico",
        last_name="Shilisia",
    )


@pytest.fixture
def consultant(db):
    return User.objects.create_user(
        username="peter",
        email="peter@cps.co.ke",
        role=Role.CONSULTANT,
        first_name="Peter",
        last_name="Mwakughu",
    )


@pytest.fixture
def viewer(db):
    return User.objects.create_user(username="viewer", email="viewer@cps.co.ke", role=Role.VIEWER)


@pytest.fixture
def customer(db, kenya):
    return Customer.objects.create(name="Kenchic", slug="kenchic", country=kenya)


@pytest.fixture
def tenant(db, customer):
    return CustomerTenant.objects.create(
        customer=customer,
        label="Head office",
        tenant_id="3f2504e0-4f89-11d3-9a0c-0305e82c3301",
        primary_domain="kenchic.co.ke",
        is_default=True,
    )


@pytest.fixture
def engagement(db, customer, kenya, consultant):
    return Engagement.objects.create(
        customer=customer, title="Copilot readiness", country=kenya, lead=consultant
    )


@pytest.fixture
def canonical_control(db):
    domain = CanonicalDomain.objects.create(code="IAM", name="Identity", order=1)
    return CanonicalControl.objects.create(
        domain=domain,
        code="IAM-001",
        name="Multi-factor authentication enforced for all users",
    )


@pytest.fixture
def framework(db, canonical_control):
    """A one-control framework with a failing rule, enough to exercise scoring."""
    framework = Framework.objects.create(
        slug="test-framework",
        name="Test framework",
        version="1.0",
        status=FrameworkStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    pillar = Pillar.objects.create(
        framework=framework, code="IDENTITY", name="Identity", weight=1, order=0
    )
    control = Control.objects.create(
        pillar=pillar,
        code="ID-01",
        name="MFA coverage",
        evidence_source=EvidenceSource.COLLECTOR,
        collector_key="entra.mfa_coverage",
        payload_path="coverage_pct",
        weight=1,
        order=0,
    )
    ScoringRule.objects.create(
        control=control,
        order=0,
        expression="coverage_pct < 80",
        score=40,
        severity=Severity.HIGH,
        finding_text="Only {coverage_pct}% of users are enrolled in MFA.",
    )
    ControlMapping.objects.create(canonical=canonical_control, control=control)
    return framework


@pytest.fixture(autouse=True)
def _tasks_run_inline(settings):
    """Tests assert on a task's results straight after the view returns.

    Development runs tasks on a background thread when there is no broker
    (apps/core/dispatch.py); a test would race it. Inline keeps them
    deterministic. The thread path has its own test.
    """
    settings.TASKS_IN_BACKGROUND_THREAD = False
