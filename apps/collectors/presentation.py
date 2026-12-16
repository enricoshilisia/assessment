"""Shaping collector payloads for display.

Used by both the on-screen data view and the Excel export. Sharing this matters:
two representations of the same evidence that flatten it differently will
eventually disagree, and a consultant reading one and quoting the other is
exactly how a wrong number reaches a client.
"""

from __future__ import annotations

from typing import Any

#: Excel caps a cell at 32,767 characters; the screen has no such limit but a
#: cell that long is unreadable anyway.
MAX_CELL = 32000


def is_table(value: Any) -> bool:
    """Whether a value is a list of records worth its own table."""
    return (
        isinstance(value, list) and len(value) > 0 and all(isinstance(item, dict) for item in value)
    )


def stringify(value: Any) -> str:
    """Render any payload value as a single readable string."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float, str)):
        return str(value)[:MAX_CELL]
    if isinstance(value, (list, tuple)):
        return ", ".join(stringify(v) for v in value)[:MAX_CELL]
    if isinstance(value, dict):
        return "; ".join(f"{k}={stringify(v)}" for k, v in value.items())[:MAX_CELL]
    return str(value)[:MAX_CELL]


def humanise(key: str) -> str:
    """`cross_border_replicated` -> `Cross border replicated`."""
    return key.replace("_", " ").strip().capitalize()


#: Columns that identify a row, hoisted to the front wherever they appear.
#: A table whose first column is "sku" rather than "name" is materially harder
#: to read, and alphabetical order alone would produce exactly that.
_IDENTITY_COLUMNS = [
    "name",
    "display_name",
    "displayName",
    "id",
    "domain",
    "code",
    "key",
    "policy",
    "location",
    "region",
]


def table_columns(rows: list[dict]) -> list[str]:
    """Union of keys across rows, in a stable, readable order.

    Deliberately not first-seen order. PostgreSQL JSONB does not preserve key
    order — it stores keys sorted by length then bytewise — so a payload written
    as ``{name, location, sku}`` reads back as ``{sku, name, location}``. Column
    order would therefore differ between SQLite and PostgreSQL, and two exports
    of the same estate would not line up.

    Identity columns first, then everything else alphabetically: stable on both
    backends, and predictable for anyone comparing two runs.

    Records from the same collector are not guaranteed to be uniform — an Azure
    resource missing an optional property would silently lose a column if this
    took the first row alone — so the union is taken across every row.
    """
    seen: set[str] = set()
    for row in rows:
        seen.update(row)

    leading = [c for c in _IDENTITY_COLUMNS if c in seen]
    remaining = sorted(seen - set(leading))
    return leading + remaining


def structure_payload(payload: Any) -> dict:
    """Split a payload into headline scalars and detail tables.

    Returns ``{"scalars": [(key, value_str), ...], "tables": {name: {...}}}``.
    Nested dicts are rendered inline as scalars: they are almost always small
    summary objects, and promoting them to tables would bury the numbers a
    consultant is actually looking for.
    """
    scalars: list[tuple[str, str]] = []
    tables: dict[str, dict] = {}

    if not isinstance(payload, dict):
        return {"scalars": [], "tables": {}, "raw": stringify(payload)}

    for key, value in payload.items():
        if is_table(value):
            rows = value
            tables[key] = {
                "label": humanise(key),
                "columns": table_columns(rows),
                "rows": rows,
                "count": len(rows),
            }
        else:
            scalars.append((humanise(key), stringify(value)))

    return {"scalars": scalars, "tables": tables, "raw": ""}


def structure_run(run) -> list[dict]:
    """Every successful collector on a run, shaped for display."""
    from .models import ResultStatus

    structured = []
    for result in run.results.order_by("service", "collector_key"):
        if result.status != ResultStatus.OK:
            continue
        shaped = structure_payload(result.payload)
        structured.append(
            {
                "key": result.collector_key,
                "service": result.service,
                "auth_tier": (result.auth_tier or "").upper(),
                "collected_at": result.collected_at,
                "duration_ms": result.duration_ms,
                "endpoint": result.endpoint,
                **shaped,
            }
        )
    return structured
