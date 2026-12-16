"""Sandboxed expression evaluation. BUILD_PLAN §5.4, §9 Phase 4.

Scoring rule expressions run in a restricted evaluator with a whitelist, never
``eval()``. Framework authors are trusted staff, but the sandbox stops an
authoring mistake becoming remote code execution.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from simpleeval import (
    AttributeDoesNotExist,
    FunctionNotDefined,
    InvalidExpression,
    NameNotDefined,
    SimpleEval,
)

logger = logging.getLogger(__name__)


class ExpressionError(Exception):
    """A scoring expression is malformed or references something unavailable."""


def _safe_len(value):
    try:
        return len(value)
    except TypeError:
        return 0


def _pct(part, whole):
    try:
        return round(float(part) / float(whole) * 100, 2) if whole else 0.0
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _get(payload, path, default=None):
    """Dotted lookup so expressions can reach nested payload values."""
    current: Any = payload
    for part in str(path).split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, (list, tuple)) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return default
        if current is None:
            return default
    return current


#: The whitelist. Deliberately small: anything that can open a file, import a
#: module, or reach an object's internals is absent.
SAFE_FUNCTIONS = {
    "len": _safe_len,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": lambda values: sum(v for v in values if isinstance(v, (int, float))),
    "round": round,
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "any": any,
    "all": all,
    "sorted": sorted,
    "pct": _pct,
    "get": _get,
    "lower": lambda s: str(s).lower(),
    "upper": lambda s: str(s).upper(),
    "contains": lambda haystack, needle: needle in (haystack or []),
}

SAFE_NAMES = {"True": True, "False": False, "None": None}

#: Patterns rejected before evaluation. simpleeval already blocks these, but
#: refusing them up front gives the framework author a clearer error than an
#: evaluator exception.
_FORBIDDEN = re.compile(
    r"(__|\bimport\b|\bexec\b|\beval\b|\bopen\b|\bcompile\b|\bglobals\b|\blocals\b|"
    r"\bgetattr\b|\bsetattr\b|\bdelattr\b|\bsubprocess\b|\bos\b\.)"
)


def _flatten(payload: dict, prefix: str = "") -> dict:
    """Expose nested payload keys as ``parent_child`` names.

    Lets an author write ``organization_country_code`` as well as
    ``get(payload, "organization.country_code")``.
    """
    flat: dict[str, Any] = {}
    for key, value in (payload or {}).items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{name}_"))
        else:
            flat[name] = value
    return flat


def build_context(payload: dict | None, extra: dict | None = None) -> dict:
    """The names a scoring expression can reference."""
    payload = payload or {}
    context = {**SAFE_NAMES, **_flatten(payload)}
    # Top-level keys stay available under their own names, and the whole payload
    # is reachable for get() lookups.
    context.update({k: v for k, v in payload.items() if isinstance(k, str) and k.isidentifier()})
    context["payload"] = payload
    if extra:
        context.update(extra)
    return context


def evaluate(expression: str, payload: dict | None, extra: dict | None = None) -> Any:
    """Evaluate one expression against a payload.

    Raises ``ExpressionError`` on anything malformed; the caller decides whether
    that skips the rule or fails the control.
    """
    if not expression or not expression.strip():
        raise ExpressionError("Empty expression.")
    if _FORBIDDEN.search(expression):
        raise ExpressionError(
            f"Expression rejected — it references a forbidden construct: {expression!r}"
        )

    evaluator = SimpleEval(functions=dict(SAFE_FUNCTIONS), names=build_context(payload, extra))
    try:
        return evaluator.eval(expression)
    except (NameNotDefined, AttributeDoesNotExist) as exc:
        # A missing key usually means the collector was skipped, not that the
        # framework is wrong — the caller treats this as "cannot evaluate".
        raise ExpressionError(f"Expression references something unavailable: {exc}") from exc
    except FunctionNotDefined as exc:
        raise ExpressionError(f"Function not permitted in a scoring expression: {exc}") from exc
    except InvalidExpression as exc:
        raise ExpressionError(f"Invalid expression {expression!r}: {exc}") from exc
    except Exception as exc:
        raise ExpressionError(f"Expression {expression!r} failed: {exc}") from exc


def evaluate_bool(expression: str, payload: dict | None, extra: dict | None = None) -> bool:
    return bool(evaluate(expression, payload, extra))


def render_template(template: str, payload: dict | None, extra: dict | None = None) -> str:
    """Fill ``{placeholder}`` slots in finding text from the payload.

    Numbers reach the report through this path, not through the AI layer — §11
    point 3: never let the model write a percentage.
    """
    context = build_context(payload, extra)

    def substitute(match):
        key = match.group(1).strip()
        value = context.get(key)
        if value is None:
            value = _get(payload or {}, key)
        if value is None:
            return match.group(0)
        if isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
            # Lists of names read as prose in a report, not as a Python repr.
            return ", ".join(value) or "none"
        return str(value)

    return re.sub(r"\{([a-zA-Z0-9_.]+)\}", substitute, template or "")
