"""Shared base for Tier A Microsoft Graph collectors."""

from apps.collectors.auth import tier_a_credential
from apps.collectors.base import BaseCollector
from apps.collectors.graph_client import GraphRestClient
from apps.core.models import AuthTier


class GraphCollector(BaseCollector):
    """Authenticates once per collector against the customer's tenant."""

    service = "graph"
    auth_tier = AuthTier.A

    def authenticate(self, consent):
        return GraphRestClient(tier_a_credential(consent.tenant_guid))
