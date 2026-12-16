"""Append-only audit log and the §5.1 permission matrix."""

import pytest

from apps.accounts.models import CAPABILITIES, Role
from apps.audit.models import AuditEvent
from apps.audit.services import record


def test_record_writes_an_event(admin_user):
    event = record(actor=admin_user, action="test.action", target=admin_user)

    assert event.pk is not None
    assert event.actor_label == str(admin_user)
    assert event.target_label == str(admin_user)


def test_events_cannot_be_modified(admin_user):
    event = record(actor=admin_user, action="test.action")

    event.action = "tampered"
    with pytest.raises(PermissionError, match="append-only"):
        event.save()


def test_events_cannot_be_deleted(admin_user):
    event = record(actor=admin_user, action="test.action")

    with pytest.raises(PermissionError, match="append-only"):
        event.delete()

    with pytest.raises(PermissionError, match="append-only"):
        AuditEvent.objects.all().delete()


def test_secrets_are_scrubbed_from_metadata(admin_user):
    event = record(
        actor=admin_user,
        action="test.action",
        metadata={
            "client_secret": "s3cr3t",
            "username": "peter",
            "nested": {"password": "hunter2", "keep": "visible"},
        },
    )

    assert event.metadata["client_secret"] == "[redacted]"
    assert event.metadata["nested"]["password"] == "[redacted]"
    assert event.metadata["username"] == "peter"
    assert event.metadata["nested"]["keep"] == "visible"


def test_record_never_raises(admin_user):
    """An audit failure must not roll back the operation being audited."""
    assert record(actor=admin_user, action="x", metadata={"weird": object()}) is not None


# --------------------------------------------------------------------------
# Permission matrix — BUILD_PLAN §5.1
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "capability,role,expected",
    [
        ("invite_users", Role.PLATFORM_ADMIN, True),
        ("invite_users", Role.PRACTICE_LEAD, False),
        ("approve_report", Role.PRACTICE_LEAD, True),
        ("approve_report", Role.CONSULTANT, False),
        ("run_collection", Role.CONSULTANT, True),
        ("run_collection", Role.ANALYST, False),
        ("enter_assertions", Role.ANALYST, True),
        ("enter_assertions", Role.VIEWER, False),
        ("override_score", Role.CONSULTANT, True),
        ("override_score", Role.ANALYST, False),
        ("view_dashboard", Role.VIEWER, True),
        ("read_audit_log", Role.CONSULTANT, False),
        ("manage_credentials", Role.PRACTICE_LEAD, True),
        ("manage_credentials", Role.CONSULTANT, False),
    ],
)
def test_capability_matrix(db, consultant, capability, role, expected):
    consultant.role = role
    assert consultant.can(capability) is expected


def test_unknown_capability_is_a_programming_error(consultant):
    with pytest.raises(ValueError, match="Unknown capability"):
        consultant.can("fly")


def test_deactivated_user_holds_no_capabilities(consultant):
    consultant.is_active = False
    assert consultant.can("run_collection") is False
    assert consultant.capabilities == set()


def test_every_capability_is_granted_to_someone():
    """A capability nobody holds is almost certainly a typo in the matrix."""
    for capability, roles in CAPABILITIES.items():
        assert roles, f"{capability} is granted to no role"
