"""Excel export of a collection run.

An interim deliverable. The real output is the branded Word/PDF from the CPS
template (§10), but that needs the template and a scored assessment. This puts
the collected evidence in a consultant's hands the moment a run finishes, in the
format they will actually manipulate it in.

Deliberately raw: it exports what was collected, not a scored judgement. Nothing
here should be sent to a client as-is — it carries no provenance annex, no
jurisdiction overlay and no human review.

Styled to the same Fluent palette as the console, because a consultant will open
this in front of a client even when told not to, and a default-formatted
spreadsheet reads as a database dump rather than as work product.
"""

from __future__ import annotations

import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from apps.collectors.presentation import is_table, stringify, table_columns

# --------------------------------------------------------------------------
# Design tokens — the console's Fluent palette
# --------------------------------------------------------------------------

INK = "242424"
INK_MUTED = "616161"
INK_FAINT = "8F8F8F"
SHELL = "0F1E2E"
BRAND = "0F6CBD"
RULE = "E1DFDD"
BAND = "FAF9F8"

SEVERITY = {
    "ok": ("0E700E", "F1FAF1"),
    "unauthorised": ("C50F1F", "FDF3F4"),
    "error": ("C50F1F", "FDF3F4"),
    "throttled": ("8A5700", "FFF4CE"),
    "skipped": ("616161", "F0F0F0"),
}

BODY = "Segoe UI"

TITLE_FONT = Font(name=BODY, size=20, bold=True, color=INK)
SUBTITLE_FONT = Font(name=BODY, size=11, color=INK_MUTED)
SECTION_FONT = Font(name=BODY, size=12, bold=True, color=INK)
HEADER_FONT = Font(name=BODY, size=9, bold=True, color="FFFFFF")
CELL_FONT = Font(name=BODY, size=10, color=INK)
MUTED_FONT = Font(name=BODY, size=9, color=INK_MUTED)
MONO_FONT = Font(name="Consolas", size=9, color=INK)
TILE_VALUE_FONT = Font(name=BODY, size=22, bold=True, color=INK)
TILE_LABEL_FONT = Font(name=BODY, size=9, color=INK_MUTED)

HEADER_FILL = PatternFill("solid", fgColor=SHELL)
BAND_FILL = PatternFill("solid", fgColor=BAND)
TILE_FILL = PatternFill("solid", fgColor="FFFFFF")

THIN = Side(style="thin", color=RULE)
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
UNDERLINE = Border(bottom=THIN)

WRAP = Alignment(vertical="top", wrap_text=True)
MIDDLE = Alignment(vertical="center")
CENTRE = Alignment(horizontal="center", vertical="center")
RIGHT = Alignment(horizontal="right", vertical="center")

#: Excel sheet names are capped at 31 characters and cannot contain []:*?/\
_INVALID_SHEET = re.compile(r"[\[\]:*?/\\]")


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _sheet_name(raw: str, used: set[str]) -> str:
    name = _INVALID_SHEET.sub("_", raw)[:31] or "Sheet"
    if name not in used:
        used.add(name)
        return name
    for n in range(2, 100):
        suffix = f"_{n}"
        candidate = f"{name[: 31 - len(suffix)]}{suffix}"
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise ValueError(f"Could not derive a unique sheet name from {raw!r}")


def _prepare(ws) -> None:
    """Every sheet starts clean: no gridlines, a left gutter, sensible defaults."""
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 2
    ws.sheet_properties.tabColor = BRAND


def _title_block(ws, title: str, subtitle: str, row: int = 2) -> int:
    ws.cell(row=row, column=2, value=title).font = TITLE_FONT
    ws.row_dimensions[row].height = 30
    ws.cell(row=row + 1, column=2, value=subtitle).font = SUBTITLE_FONT
    return row + 3


def _section(ws, row: int, text: str, width: int = 8) -> int:
    cell = ws.cell(row=row, column=2, value=text)
    cell.font = SECTION_FONT
    for column in range(2, 2 + width):
        ws.cell(row=row, column=column).border = UNDERLINE
    ws.row_dimensions[row].height = 22
    return row + 2


def _write_table(
    ws,
    row: int,
    headers: list[str],
    rows: list[list],
    *,
    widths: list[int] | None = None,
    filter_on: bool = True,
) -> int:
    """A banded table with a dark header, frozen and filterable."""
    start = row
    for index, header in enumerate(headers):
        cell = ws.cell(row=row, column=2 + index, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = MIDDLE
        cell.border = BOX
    ws.row_dimensions[row].height = 20

    for offset, record in enumerate(rows):
        row += 1
        for index, value in enumerate(record):
            cell = ws.cell(row=row, column=2 + index, value=value)
            cell.font = CELL_FONT
            cell.alignment = WRAP
            cell.border = BOX
            # Banding rather than gridlines: easier to track a row across many
            # columns, which is what these tables are actually used for.
            if offset % 2:
                cell.fill = BAND_FILL

    if widths:
        for index, width in enumerate(widths):
            ws.column_dimensions[get_column_letter(2 + index)].width = width

    if filter_on and rows:
        first = get_column_letter(2)
        last = get_column_letter(1 + len(headers))
        ws.auto_filter.ref = f"{first}{start}:{last}{row}"
    ws.freeze_panes = ws.cell(row=start + 1, column=2)
    return row + 2


def _tile(ws, row: int, column: int, value, label: str, accent: str | None = None) -> None:
    """A stat tile, mirroring the console's overview cards."""
    ws.merge_cells(start_row=row, start_column=column, end_row=row, end_column=column + 1)
    ws.merge_cells(start_row=row + 1, start_column=column, end_row=row + 1, end_column=column + 1)

    value_cell = ws.cell(row=row, column=column, value=value)
    value_cell.font = Font(name=BODY, size=22, bold=True, color=accent or INK)
    value_cell.alignment = Alignment(horizontal="left", vertical="center")
    value_cell.fill = TILE_FILL

    label_cell = ws.cell(row=row + 1, column=column, value=label)
    label_cell.font = TILE_LABEL_FONT
    label_cell.alignment = Alignment(horizontal="left", vertical="top", wrap_text=True)
    label_cell.fill = TILE_FILL

    for offset in (0, 1):
        for line in (row, row + 1):
            ws.cell(row=line, column=column + offset).border = BOX
    ws.row_dimensions[row].height = 34
    ws.row_dimensions[row + 1].height = 20


def _autosize(ws, first: int = 2, last: int = 20, minimum: int = 12, maximum: int = 55) -> None:
    for index in range(first, last + 1):
        letter = get_column_letter(index)
        longest = 0
        for cell in ws[letter]:
            if cell.value is None:
                continue
            longest = max(longest, min(len(str(cell.value)), maximum))
        if longest:
            ws.column_dimensions[letter].width = max(minimum, longest + 3)


# --------------------------------------------------------------------------
# Workbook
# --------------------------------------------------------------------------


def build_run_workbook(run) -> Workbook:
    wb = Workbook()
    used: set[str] = set()
    results = list(run.results.order_by("service", "collector_key"))

    counts = {}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1

    _build_summary(wb, run, results, counts, used)
    _build_collectors(wb, results, used)
    _build_key_facts(wb, results, used)
    _build_detail_sheets(wb, results, used)
    _build_quality(wb, run, used)
    return wb


def _build_summary(wb, run, results, counts, used) -> None:
    from apps.collectors.models import ResultStatus

    ws = wb.active
    ws.title = _sheet_name("Summary", used)
    _prepare(ws)

    row = _title_block(
        ws,
        run.tenant.customer.name,
        f"Collection run {run.pk} · {run.tenant.label} · {run.finished_at:%d %B %Y, %H:%M}"
        if run.finished_at
        else f"Collection run {run.pk}",
    )

    ok = counts.get(ResultStatus.OK, 0)
    failed = sum(v for k, v in counts.items() if k != ResultStatus.OK)

    row = _section(ws, row, "At a glance")
    _tile(ws, row, 2, len(results), "Collectors run")
    _tile(ws, row, 4, ok, "Succeeded", accent="0E700E")
    _tile(ws, row, 6, failed, "Not collected", accent="C50F1F" if failed else INK)
    _tile(ws, row, 8, round(run.duration_seconds or 0), "Seconds")
    row += 4

    row = _section(ws, row, "Engagement")
    details = [
        ("Customer", run.tenant.customer.name),
        ("Tenant", run.tenant.label),
        ("Primary domain", run.tenant.primary_domain or "not recorded"),
        ("Directory ID", run.tenant.tenant_id),
        ("Run status", run.get_status_display()),
        ("Triggered by", str(run.triggered_by)),
        ("Started", run.started_at.strftime("%d %b %Y %H:%M") if run.started_at else "—"),
        ("Finished", run.finished_at.strftime("%d %b %Y %H:%M") if run.finished_at else "—"),
        ("Exported", datetime.now().strftime("%d %b %Y %H:%M")),
    ]
    for label, value in details:
        ws.cell(row=row, column=2, value=label).font = MUTED_FONT
        cell = ws.cell(row=row, column=3, value=value)
        cell.font = MONO_FONT if label in {"Directory ID", "Primary domain"} else CELL_FONT
        row += 1
    row += 1

    # Outcome breakdown, with a chart. Kept small: it answers "how much of this
    # estate did we actually see", which is the first question of any review.
    row = _section(ws, row, "Collection outcome")
    chart_start = row
    ws.cell(row=row, column=2, value="Outcome").font = HEADER_FONT
    ws.cell(row=row, column=2).fill = HEADER_FILL
    ws.cell(row=row, column=3, value="Collectors").font = HEADER_FONT
    ws.cell(row=row, column=3).fill = HEADER_FILL
    row += 1

    for status, label in [
        (ResultStatus.OK, "Succeeded"),
        (ResultStatus.UNAUTHORISED, "Unauthorised"),
        (ResultStatus.ERROR, "Error"),
        (ResultStatus.SKIPPED, "Skipped"),
        (ResultStatus.THROTTLED, "Throttled"),
    ]:
        count = counts.get(status, 0)
        if not count:
            continue
        name_cell = ws.cell(row=row, column=2, value=label)
        colour, fill = SEVERITY.get(status, (INK, "FFFFFF"))
        name_cell.font = Font(name=BODY, size=10, bold=True, color=colour)
        name_cell.fill = PatternFill("solid", fgColor=fill)
        name_cell.border = BOX
        value_cell = ws.cell(row=row, column=3, value=count)
        value_cell.font = CELL_FONT
        value_cell.alignment = RIGHT
        value_cell.border = BOX
        row += 1

    if row > chart_start + 1:
        chart = BarChart()
        chart.type = "bar"
        chart.style = 2
        chart.title = None
        chart.legend = None
        chart.height = 4.5
        chart.width = 11
        data = Reference(ws, min_col=3, min_row=chart_start, max_row=row - 1)
        categories = Reference(ws, min_col=2, min_row=chart_start + 1, max_row=row - 1)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(categories)
        chart.y_axis.majorGridlines = None
        ws.add_chart(chart, f"F{chart_start}")

    row += 2

    # The provenance note. This workbook will be opened in front of a client
    # eventually, whatever the intent; it should say what it is.
    row = _section(ws, row, "About this export")
    notes = [
        "Interim export of collected evidence, produced directly from API responses.",
        "Not a client deliverable: no scoring, no jurisdiction overlay, no provenance "
        "annex and no human review.",
    ]
    if failed:
        notes.append(
            f"{failed} collectors did not run. The sections they answer are ABSENT from "
            f"this workbook — they were not assessed and found clean. See the Collectors "
            f"sheet for the reason in each case."
        )
    for note in notes:
        cell = ws.cell(row=row, column=2, value=note)
        cell.font = Font(
            name=BODY,
            size=9,
            italic=True,
            color="C50F1F" if note.startswith(str(failed)) and failed else INK_MUTED,
        )
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=9)
        cell.alignment = WRAP
        ws.row_dimensions[row].height = 28
        row += 1

    for column, width in [
        ("B", 22),
        ("C", 24),
        ("D", 14),
        ("E", 14),
        ("F", 14),
        ("G", 14),
        ("H", 14),
        ("I", 14),
    ]:
        ws.column_dimensions[column].width = width


def _build_collectors(wb, results, used) -> None:
    ws = wb.create_sheet(_sheet_name("Collectors", used))
    _prepare(ws)
    row = _title_block(
        ws,
        "Collectors",
        "Every collector attempted, including those that did not run.",
    )

    rows = []
    for result in results:
        rows.append(
            [
                result.collector_key,
                result.service,
                (result.auth_tier or "").upper(),
                result.get_status_display(),
                result.duration_ms,
                (result.error_detail or "").replace("\n", " ").strip(),
            ]
        )

    end = _write_table(
        ws,
        row,
        ["Collector", "Service", "Tier", "Status", "Duration (ms)", "Detail"],
        rows,
        widths=[34, 20, 6, 15, 14, 80],
    )

    # Colour the status column after the fact so the pill reads at a glance.
    for offset, result in enumerate(results):
        cell = ws.cell(row=row + 1 + offset, column=5)
        colour, fill = SEVERITY.get(result.status, (INK, "FFFFFF"))
        cell.font = Font(name=BODY, size=10, bold=True, color=colour)
        cell.fill = PatternFill("solid", fgColor=fill)
        cell.alignment = CENTRE
        ws.cell(row=row + 1 + offset, column=6).alignment = RIGHT
    _ = end


def _build_key_facts(wb, results, used) -> None:
    from apps.collectors.models import ResultStatus

    ws = wb.create_sheet(_sheet_name("Key facts", used))
    _prepare(ws)
    row = _title_block(
        ws,
        "Key facts",
        "Every headline value from every successful collector, in one list.",
    )

    header_row = row
    for index, header in enumerate(["Collector", "Metric", "Value"]):
        cell = ws.cell(row=row, column=2 + index, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = MIDDLE
        cell.border = BOX
    ws.row_dimensions[row].height = 20
    row += 1

    for result in results:
        if result.status != ResultStatus.OK or not isinstance(result.payload, dict):
            continue
        facts = [
            (key, value)
            for key, value in result.payload.items()
            if not is_table(value)
            and not isinstance(value, dict)
            # An empty list is already summarised by its accompanying count;
            # rendering it produces a blank row that says nothing.
            and not (isinstance(value, (list, tuple)) and not value)
        ]
        if not facts:
            continue

        # A grouping row per collector, so the sheet reads as sections rather
        # than as three thousand undifferentiated rows.
        group = ws.cell(row=row, column=2, value=result.collector_key)
        group.font = Font(name=BODY, size=10, bold=True, color="FFFFFF")
        group.fill = PatternFill("solid", fgColor=BRAND)
        ws.merge_cells(start_row=row, start_column=2, end_row=row, end_column=4)
        group.alignment = MIDDLE
        ws.row_dimensions[row].height = 18
        row += 1

        for index, (key, value) in enumerate(facts):
            ws.cell(row=row, column=2, value="").border = BOX
            metric = ws.cell(row=row, column=3, value=key.replace("_", " ").capitalize())
            metric.font = CELL_FONT
            metric.border = BOX
            rendered = ws.cell(row=row, column=4, value=stringify(value))
            rendered.font = MONO_FONT
            rendered.alignment = WRAP
            rendered.border = BOX
            if index % 2:
                for column in (2, 3, 4):
                    ws.cell(row=row, column=column).fill = BAND_FILL
            row += 1

    ws.freeze_panes = ws.cell(row=header_row + 1, column=2)
    ws.column_dimensions["B"].width = 3
    ws.column_dimensions["C"].width = 36
    ws.column_dimensions["D"].width = 70


def _build_detail_sheets(wb, results, used) -> None:
    from apps.collectors.models import ResultStatus

    for result in results:
        if result.status != ResultStatus.OK or not isinstance(result.payload, dict):
            continue
        for key, value in result.payload.items():
            if not is_table(value):
                continue

            short = result.collector_key.split(".", 1)[-1]
            ws = wb.create_sheet(_sheet_name(f"{short}_{key}", used))
            _prepare(ws)
            row = _title_block(
                ws,
                key.replace("_", " ").capitalize(),
                f"{len(value)} records from {result.collector_key}",
            )

            columns = table_columns(value)
            _write_table(
                ws,
                row,
                [c.replace("_", " ").capitalize() for c in columns],
                [[stringify(item.get(column)) for column in columns] for item in value],
            )
            _autosize(ws, first=2, last=1 + len(columns), maximum=42)


def _build_quality(wb, run, used) -> None:
    flags = list(run.quality_flags.all())
    if not flags:
        return

    ws = wb.create_sheet(_sheet_name("Data quality", used))
    _prepare(ws)
    row = _title_block(
        ws,
        "Data quality",
        "Where two sources disagreed. Flagged rather than silently resolved.",
    )
    _write_table(
        ws,
        row,
        ["Severity", "Description", "Conflicting values", "Resolved by"],
        [
            [
                flag.get_severity_display(),
                flag.description,
                stringify(flag.values),
                str(flag.resolved_by) if flag.resolved_by else "unresolved",
            ]
            for flag in flags
        ],
        widths=[14, 60, 40, 20],
    )


def run_workbook_filename(run) -> str:
    from django.utils.text import slugify

    stamp = (run.finished_at or run.created_at).strftime("%Y%m%d-%H%M")
    return f"{slugify(run.tenant.customer.name)}-run{run.pk}-{stamp}.xlsx"
