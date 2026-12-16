"""Shared base for Azure Resource Manager collectors."""

from apps.collectors.auth import arm_credential
from apps.collectors.base import BaseCollector, UnauthorisedError
from apps.core.models import AuthTier


class AzureCollector(BaseCollector):
    """Tier A against ARM.

    Every Azure collector additionally needs Reader at Tenant Root Group scope
    in the customer tenant (§13.5). Consent alone is not sufficient, and the
    pre-flight health check verifies this before a session is booked.
    """

    service = "azure_arm"
    auth_tier = AuthTier.A
    required_roles = ["Reader @ Tenant Root Group"]

    def authenticate(self, consent):
        return arm_credential(consent.tenant_guid)

    @staticmethod
    def subscriptions_in_scope(tenant):
        """Subscriptions this run may read. Consultants narrow large estates
        before a run (§9 Phase 6a).

        Raises rather than returning an empty list when nothing is visible.
        That distinction is the whole point: a collector that iterates over no
        subscriptions returns ``total_accounts: 0``, which is indistinguishable
        in a report from an estate that genuinely has no storage. One is a
        clean result, the other is no access at all, and §13.6 requires the
        difference to be visible.
        """
        subscriptions = list(tenant.subscriptions.filter(is_in_scope=True))
        if not subscriptions:
            raise UnauthorisedError(
                "No Azure subscription is visible for this tenant, so nothing could be "
                "read. This is an access gap, not an empty estate — zero resources here "
                "would otherwise be indistinguishable from a clean result.",
                missing_roles=["Reader @ Tenant Root Group"],
                remediation=(
                    "Grant the CPS application Reader at Tenant Root Group scope, then "
                    "re-run. Note that subscription-level Reader is not sufficient: it "
                    "leaves management groups invisible and yields no landing zone "
                    "assessment at all. See deploy/grant-customer-roles.ps1."
                ),
            )
        return subscriptions
