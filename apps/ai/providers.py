"""Provider-agnostic narrative generation. BUILD_PLAN §11.

The abstraction exists because Azure AI Foundry is natural for a Microsoft
partner but the platform should not be hostage to it — and because a
sovereignty product routing client data through a foreign AI service without
disclosure is indefensible.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod

from django.conf import settings

logger = logging.getLogger(__name__)

#: The grounding contract, applied by every provider (§11 points 1 and 2).
GROUNDING_PREAMBLE = (
    "You are drafting a section of a professional IT assessment report for a "
    "consulting practice. Every factual claim you make must trace to the "
    "structured data supplied in this prompt. "
    "Do not introduce facts. Do not invent figures. Do not cite regulations that "
    "are not present in the supplied context. Do not soften the severity of any "
    "finding. Where you would state a number, write the placeholder token given "
    "in the data rather than the number itself. "
    "Write in British English, in measured professional prose, without marketing "
    "language."
)


class NarrativeProvider(ABC):
    name: str

    @abstractmethod
    def generate(self, prompt: str, context: dict, max_tokens: int) -> str: ...

    def system_prompt(self, extra: str = "") -> str:
        return f"{GROUNDING_PREAMBLE}\n\n{extra}".strip()


class NullProvider(NarrativeProvider):
    """Template prose, no API call. Used in tests and as the degradation path.

    BUILD_PLAN §11: "provider down → template narrative, report still generates."
    A missing AI service must never block a deliverable.
    """

    name = "null"

    def generate(self, prompt: str, context: dict, max_tokens: int) -> str:
        findings = context.get("findings", [])
        critical = [f for f in findings if f.get("severity") == "critical"]
        high = [f for f in findings if f.get("severity") == "high"]

        parts = [
            f"This assessment examined {context.get('control_count', 0)} controls across "
            f"{context.get('pillar_count', 0)} pillars for "
            f"{context.get('customer_name', 'the customer')}."
        ]
        if critical or high:
            parts.append(
                f"It identified {len(critical)} critical and {len(high)} high-severity "
                f"findings requiring attention."
            )
        else:
            parts.append("No critical or high-severity findings were identified.")
        parts.append(
            "This narrative was generated from templates because no AI provider is "
            "configured. A consultant should replace it before issue."
        )
        return " ".join(parts)


class AzureAIFoundryProvider(NarrativeProvider):
    """Primary provider for a Microsoft partner (§3)."""

    name = "azure"

    def generate(self, prompt: str, context: dict, max_tokens: int) -> str:
        import requests

        if not settings.AZURE_AI_ENDPOINT or not settings.AZURE_AI_KEY:
            raise RuntimeError("Azure AI is selected but endpoint or key is unset.")

        response = requests.post(
            f"{settings.AZURE_AI_ENDPOINT.rstrip('/')}/openai/deployments/"
            f"{settings.AZURE_AI_DEPLOYMENT}/chat/completions?api-version=2024-10-21",
            headers={"api-key": settings.AZURE_AI_KEY, "Content-Type": "application/json"},
            json={
                "messages": [
                    {"role": "system", "content": self.system_prompt()},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": max_tokens,
                "temperature": 0.3,
            },
            timeout=120,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip()


class AnthropicProvider(NarrativeProvider):
    """Alternate provider (§3, §11)."""

    name = "anthropic"

    def generate(self, prompt: str, context: dict, max_tokens: int) -> str:
        import requests

        if not settings.ANTHROPIC_API_KEY:
            raise RuntimeError("Anthropic is selected but ANTHROPIC_API_KEY is unset.")

        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": settings.ANTHROPIC_API_KEY,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": settings.ANTHROPIC_MODEL,
                "max_tokens": max_tokens,
                "system": self.system_prompt(),
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=120,
        )
        response.raise_for_status()
        return "".join(
            block.get("text", "") for block in response.json().get("content", [])
        ).strip()


_PROVIDERS = {
    "null": NullProvider,
    "azure": AzureAIFoundryProvider,
    "anthropic": AnthropicProvider,
}


def get_provider(name: str | None = None) -> NarrativeProvider:
    """Selection by environment variable, no code change to switch (§9 Phase 7)."""
    key = (name or settings.AI_NARRATIVE_PROVIDER or "null").lower()
    provider = _PROVIDERS.get(key)
    if provider is None:
        logger.warning("Unknown AI provider %r — falling back to null.", key)
        return NullProvider()
    return provider()


# --------------------------------------------------------------------------
# Numeric verification — BUILD_PLAN §11 point 4
# --------------------------------------------------------------------------

_NUMBER = re.compile(r"\b\d[\d,]*\.?\d*%?\b")


def _numbers_in(text: str) -> set[str]:
    return {match.group().rstrip("%").replace(",", "") for match in _NUMBER.finditer(text or "")}


def find_unverified_numbers(output: str, context: dict) -> list[str]:
    """Flag any number in the output that is absent from the input context.

    Structural prevention beats prompt instruction (§11). Numbers are supposed
    to be injected by template substitution after generation; anything the model
    wrote itself is suspect by definition.
    """
    context_numbers = _numbers_in(_stringify(context))
    # Small integers are almost always prose ("the three pillars") rather than
    # data, and flagging them would bury the real problems in noise.
    return sorted(
        number
        for number in _numbers_in(output)
        if number not in context_numbers and _is_significant(number)
    )


def _is_significant(number: str) -> bool:
    try:
        return float(number) >= 10
    except ValueError:
        return True


def _stringify(value) -> str:
    if isinstance(value, dict):
        return " ".join(_stringify(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_stringify(v) for v in value)
    return str(value)
