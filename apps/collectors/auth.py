"""Three-tier authentication against a customer tenant. BUILD_PLAN §13.2.

Tier A — client secret, app-only. Graph, Defender, Azure ARM.
Tier B — certificate, app-only. Exchange Online and Purview compliance.
Tier C — delegated device code. APIs still requiring user context.

All three use the single CPS multi-tenant application. No per-customer secret
exists anywhere in this module.
"""

from __future__ import annotations

import logging
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass

from django.conf import settings

from .base import UnauthorisedError

logger = logging.getLogger(__name__)

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
ARM_SCOPE = "https://management.azure.com/.default"


def _require_app_registration() -> None:
    if not settings.CPS_APP_ID:
        raise UnauthorisedError(
            "The CPS multi-tenant application is not configured (CPS_APP_ID is unset). "
            "Register it and set CPS_APP_ID before running collection.",
            remediation="Set CPS_APP_ID and CPS_APP_SECRET (BUILD_PLAN §18 step 8).",
        )


def get_secret(name: str) -> str:
    """Fetch a CPS secret, preferring Key Vault. BUILD_PLAN §13.7.

    Only two secrets exist in total: the app client secret and the Tier B
    certificate. Both in Key Vault, never in the database, never in the repo.
    Environment fallback exists for local development only.
    """
    if settings.AZURE_KEY_VAULT_URL:
        try:
            from azure.identity import DefaultAzureCredential
            from azure.keyvault.secrets import SecretClient

            client = SecretClient(
                vault_url=settings.AZURE_KEY_VAULT_URL, credential=DefaultAzureCredential()
            )
            return client.get_secret(name).value
        except Exception as exc:
            logger.error("Key Vault retrieval of %s failed: %s", name, exc.__class__.__name__)
            raise UnauthorisedError(f"Could not retrieve {name} from Key Vault.") from exc

    value = getattr(settings, name.upper().replace("-", "_"), "")
    if not value:
        raise UnauthorisedError(
            f"Secret {name!r} is not available. Configure AZURE_KEY_VAULT_URL "
            f"or set it in the environment for local development."
        )
    return value


# --------------------------------------------------------------------------
# Tier A — client secret, app-only
# --------------------------------------------------------------------------


def tier_a_credential(tenant_guid: str):
    """Client credentials flow against the customer's tenant."""
    from azure.identity import ClientSecretCredential

    _require_app_registration()
    return ClientSecretCredential(
        tenant_id=tenant_guid,
        client_id=settings.CPS_APP_ID,
        client_secret=get_secret("CPS_APP_SECRET"),
    )


def graph_client(tenant_guid: str):
    """An authenticated Microsoft Graph client for a customer tenant."""
    from msgraph import GraphServiceClient

    return GraphServiceClient(credentials=tier_a_credential(tenant_guid), scopes=[GRAPH_SCOPE])


def arm_credential(tenant_guid: str):
    """Credential for Azure Resource Manager.

    Reaching ARM additionally requires the Reader role assigned at Tenant Root
    Group scope in the customer tenant — consent alone is not sufficient
    (§13.5). The health check verifies this before a run is booked.
    """
    return tier_a_credential(tenant_guid)


# --------------------------------------------------------------------------
# Tier B — certificate, app-only
# --------------------------------------------------------------------------


@dataclass
class TierBCredential:
    """How the sidecar should present the Tier B certificate.

    ``thumbprint`` reads it from the local Windows store and never touches the
    filesystem — right for a consultant's laptop. ``pfx`` is a materialised
    file, which is what a Linux worker container gets.
    """

    kind: str  # "thumbprint" | "pfx"
    thumbprint: str = ""
    path: str = ""
    password: str = ""


@contextmanager
def tier_b_credential():
    """Resolve the Tier B certificate, in order of preference.

    1. Azure Key Vault — production. BUILD_PLAN §13.7: the private key is
       materialised inside the container, used, then deleted.
    2. A PFX on disk — a worker without Key Vault standing up yet.
    3. The local Windows certificate store, by thumbprint — development, where
       setup-entra-apps.ps1 has just created it. No private key ever reaches
       the filesystem.

    Only the first is acceptable in production. The other two exist so the
    compliance surface can be exercised now rather than leaving every Purview
    collector permanently red until Key Vault is built.
    """
    _require_app_registration()

    if settings.AZURE_KEY_VAULT_URL:
        pfx_bytes = _load_certificate_from_key_vault()
        handle, path = tempfile.mkstemp(suffix=".pfx")
        try:
            with os.fdopen(handle, "wb") as fh:
                fh.write(pfx_bytes)
            yield TierBCredential(kind="pfx", path=path)
        finally:
            try:
                os.remove(path)
            except OSError:  # pragma: no cover — best effort
                logger.warning("Could not remove temporary certificate at %s", path)
        return

    local_path = getattr(settings, "EXO_CERT_PATH", "")
    if local_path and os.path.exists(local_path):
        logger.warning(
            "Tier B is using a certificate file on disk. Development only; production "
            "must use Key Vault (BUILD_PLAN §13.7)."
        )
        yield TierBCredential(
            kind="pfx", path=local_path, password=getattr(settings, "EXO_CERT_PASSWORD", "")
        )
        return

    thumbprint = getattr(settings, "EXO_CERT_THUMBPRINT", "")
    if thumbprint:
        logger.warning(
            "Tier B is using the local certificate store. Development only; a worker "
            "container has no such store."
        )
        yield TierBCredential(kind="thumbprint", thumbprint=thumbprint.strip().upper())
        return

    raise UnauthorisedError(
        "No Tier B certificate is configured, so the Purview and Exchange compliance "
        "collectors cannot run.",
        remediation=(
            "Production: set AZURE_KEY_VAULT_URL and upload the certificate. "
            "Development on Windows: set EXO_CERT_THUMBPRINT to the thumbprint of the "
            "certificate created by deploy/setup-entra-apps.ps1."
        ),
    )


def _load_certificate_from_key_vault() -> bytes:
    import base64

    from azure.identity import DefaultAzureCredential
    from azure.keyvault.secrets import SecretClient

    client = SecretClient(
        vault_url=settings.AZURE_KEY_VAULT_URL, credential=DefaultAzureCredential()
    )
    # A Key Vault certificate's private key is retrieved through the secrets
    # endpoint, base64-encoded.
    secret = client.get_secret(settings.EXO_CERT_NAME)
    return base64.b64decode(secret.value)


# --------------------------------------------------------------------------
# Tier C — delegated, device code
# --------------------------------------------------------------------------


def tier_c_device_code(tenant_guid: str, on_prompt):
    """Begin a device code flow.

    The consultant reads the code to the customer admin, who enters it on their
    own device. The token lives in Redis for the run and is discarded; nothing
    persists beyond a DelegatedSession audit row (§13.2).
    """
    from azure.identity import DeviceCodeCredential

    _require_app_registration()
    return DeviceCodeCredential(
        tenant_id=tenant_guid,
        client_id=settings.CPS_APP_ID,
        prompt_callback=lambda verification_uri, user_code, expires_on: on_prompt(
            {"uri": verification_uri, "code": user_code, "expires_on": expires_on}
        ),
    )
