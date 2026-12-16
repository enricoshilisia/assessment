"""Build a working default report template.

BUILD_PLAN §18 step 2 is "obtain the CPS report template .docx and map its
placeholders against §10". Until that arrives nothing can be generated at all,
because docxtpl needs a document to render into.

This generates a complete, presentable template that honours the §10
placeholder contract: cover, running header and footer, summary tiles, tables
with row loops, a card per finding coloured by severity, and annexes. It is
unbranded beyond a neutral blue so the eventual CPS template has a known-good
reference for which variables exist and how the loops are written.

Idempotent: re-running with --force replaces the generated file, and never
touches an uploaded one.

Authoring notes for anyone writing a template by hand in Word:

- ``{%tr for %}`` / ``{%tr endfor %}`` each sit alone in their own table row;
  docxtpl deletes those rows and repeats the one between.
- ``{%p ... %}`` tags sit alone in their own paragraph, which is removed.
- ``{% cellbg x %}`` at the start of a cell shades that cell with hex colour x.
- Use ``phase['items']``, never ``phase.items``: Jinja resolves attributes
  before keys, so the dotted form returns the dict's items() method.
"""

from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand
from django.db import transaction

GENERATED_NAME = "CPS default (generated)"

FONT = "Segoe UI"
INK = "242424"
MUTED = "616161"
BRAND = "0F6CBD"
BRAND_DARK = "0C3B5E"
TINT = "EBF3FC"
RULE = "D1D1D1"
ZEBRA = "F5F5F5"


# --------------------------------------------------------------------------
# Low-level helpers (python-docx exposes none of these directly)
# --------------------------------------------------------------------------


def _rgb(hex_colour):
    from docx.shared import RGBColor

    return RGBColor.from_string(hex_colour)


def _set_fonts(rpr_parent, name=FONT):
    """Set the font on every script and drop theme fonts, which would win."""
    from docx.oxml.ns import qn

    rpr = rpr_parent.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = rpr.makeelement(qn("w:rFonts"), {})
        rpr.insert(0, fonts)
    for attr in list(fonts.attrib):
        if attr.endswith("Theme"):
            del fonts.attrib[attr]
    for script in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(script), name)


# CT_TblPr is a sequence: Word reports a damaged file if children are out of order.
_TBLPR_ORDER = [
    "tblStyle",
    "tblpPr",
    "tblOverlap",
    "bidiVisual",
    "tblStyleRowBandSize",
    "tblStyleColBandSize",
    "tblW",
    "jc",
    "tblCellSpacing",
    "tblInd",
    "tblBorders",
    "shd",
    "tblLayout",
    "tblCellMar",
    "tblLook",
    "tblCaption",
    "tblDescription",
]


def _put(tbl_pr, element):
    """Replace-or-insert a tblPr child at its schema position."""
    from docx.oxml.ns import qn

    name = element.tag.split("}")[1]
    for old in tbl_pr.findall(qn(f"w:{name}")):
        tbl_pr.remove(old)
    rank = _TBLPR_ORDER.index(name)
    for index, child in enumerate(tbl_pr):
        child_name = child.tag.split("}")[1]
        if child_name in _TBLPR_ORDER and _TBLPR_ORDER.index(child_name) > rank:
            tbl_pr.insert(index, element)
            return
    tbl_pr.append(element)


def _shade(cell, hex_colour):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    for old in tc_pr.findall(qn("w:shd")):
        tc_pr.remove(old)
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_colour)
    tc_pr.append(shd)


def _borders(table, colour=RULE, inside_vertical=False, outer=True):
    """Hairline horizontal rules: reads as a modern table, not a spreadsheet."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        element = OxmlElement(f"w:{edge}")
        visible = (
            edge == "insideH"
            or (edge in ("top", "bottom") and outer)
            or (edge == "insideV" and inside_vertical)
        )
        element.set(qn("w:val"), "single" if visible else "nil")
        if visible:
            element.set(qn("w:sz"), "4")
            element.set(qn("w:space"), "0")
            element.set(qn("w:color"), colour)
        borders.append(element)
    _put(tbl_pr, borders)


def _cell_margins(table, top=70, bottom=70, left=100, right=100):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    margins = OxmlElement("w:tblCellMar")
    for edge, value in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
        element = OxmlElement(f"w:{edge}")
        element.set(qn("w:w"), str(value))
        element.set(qn("w:type"), "dxa")
        margins.append(element)
    _put(tbl_pr, margins)
    # Word pulls a table left by its cell margin; indent it back so the table
    # edge lines up with body text and the cover band stays inside the margins.
    indent = OxmlElement("w:tblInd")
    indent.set(qn("w:w"), str(left))
    indent.set(qn("w:type"), "dxa")
    _put(tbl_pr, indent)


def _repeat_header(row):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tr_pr = row._tr.get_or_add_trPr()
    element = OxmlElement("w:tblHeader")
    element.set(qn("w:val"), "true")
    tr_pr.append(element)


def _keep_row_together(row):
    from docx.oxml import OxmlElement

    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))


def _write(cell_or_paragraph, text, *, size=9.5, bold=False, colour=INK, italic=False):
    """Replace a cell's (or paragraph's) content with one formatted run."""
    from docx.shared import Pt

    paragraph = (
        cell_or_paragraph.paragraphs[0]
        if hasattr(cell_or_paragraph, "paragraphs")
        else cell_or_paragraph
    )
    for run in list(paragraph.runs):
        run._r.getparent().remove(run._r)
    paragraph.paragraph_format.space_after = Pt(0)
    paragraph.paragraph_format.space_before = Pt(0)
    run = paragraph.add_run(text)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = _rgb(colour)
    return paragraph


def _field(paragraph, instruction):
    """A Word field such as PAGE or NUMPAGES."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    for kind, text in (("begin", None), (None, instruction), ("separate", None), ("end", None)):
        if kind:
            element = OxmlElement("w:fldChar")
            element.set(qn("w:fldCharType"), kind)
        else:
            element = OxmlElement("w:instrText")
            element.set(qn("xml:space"), "preserve")
            element.text = f" {text} "
        run._r.append(element)
    return run


def _tag(document, text):
    """A {%p %} control paragraph. docxtpl removes it from the output."""
    return document.add_paragraph(text)


# --------------------------------------------------------------------------
# Building blocks
# --------------------------------------------------------------------------


def _table(document, headers, widths_cm, *, loop=None, cells=None, empty=None):
    """A data table: shaded header, hairline rules, optional docxtpl row loop.

    ``loop`` is e.g. "f in quick_wins"; ``cells`` are the per-row templates.
    ``empty`` is printed instead of the table when the list is empty, so a
    section is never silently blank.
    """
    from docx.shared import Cm

    if loop and empty:
        collection = loop.split(" in ", 1)[1]
        _tag(document, "{%p if " + collection + " %}")

    rows = 1 + (3 if loop else 0)
    table = document.add_table(rows=rows, cols=len(headers))
    table.autofit = False
    _borders(table)
    _cell_margins(table)
    header = table.rows[0]
    _repeat_header(header)
    for index, (cell, title) in enumerate(zip(header.cells, headers, strict=True)):
        _shade(cell, BRAND_DARK)
        _write(cell, title, size=8.5, bold=True, colour="FFFFFF")
        cell.width = Cm(widths_cm[index])

    if loop:
        _write(table.rows[1].cells[0], "{%tr for " + loop + " %}", size=8)
        body = table.rows[2]
        _keep_row_together(body)
        for index, (cell, template) in enumerate(zip(body.cells, cells, strict=True)):
            text, style = template if isinstance(template, tuple) else (template, {})
            _write(cell, text, **style)
            cell.width = Cm(widths_cm[index])
        _write(table.rows[3].cells[0], "{%tr endfor %}", size=8)

    for row in table.rows:
        for index, cell in enumerate(row.cells):
            cell.width = Cm(widths_cm[index])

    if loop and empty:
        _tag(document, "{%p else %}")
        _muted(document, empty)
        _tag(document, "{%p endif %}")
    _spacer(document)
    return table


def _muted(document, text):
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    run = paragraph.add_run(text)
    run.font.color.rgb = _rgb(MUTED)
    run.font.italic = True
    run.font.size = Pt(9.5)
    return paragraph


def _lead(document, text):
    """Explanatory sentence under a heading."""
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    run = paragraph.add_run(text)
    run.font.color.rgb = _rgb(MUTED)
    run.font.size = Pt(9.5)
    return paragraph


def _spacer(document, points=4):
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_after = Pt(points)
    paragraph.paragraph_format.space_before = Pt(0)
    for run in paragraph.runs:
        run.font.size = Pt(2)
    return paragraph


def _tiles(document, tiles):
    """A row of KPI tiles: large value over a small label."""
    from docx.shared import Cm, Pt

    table = document.add_table(rows=1, cols=len(tiles))
    table.autofit = False
    _borders(table, colour="FFFFFF", outer=False)
    _cell_margins(table, top=140, bottom=140, left=160, right=160)
    width = 17.0 / len(tiles)
    for cell, (value, label, colour) in zip(table.rows[0].cells, tiles, strict=True):
        cell.width = Cm(width)
        _shade(cell, TINT)
        _write(cell, value, size=20, bold=True, colour=colour)
        label_paragraph = cell.add_paragraph()
        label_paragraph.paragraph_format.space_before = Pt(2)
        run = label_paragraph.add_run(label.upper())
        run.font.size = Pt(7.5)
        run.font.bold = True
        run.font.color.rgb = _rgb(MUTED)
    _spacer(document, 8)
    return table


def _finding_cards(document, collection, heading):
    """One card per finding: a severity-coloured title bar over labelled rows."""
    from docx.shared import Cm, Pt

    _tag(document, "{%p if " + collection + " %}")
    document.add_heading(heading + " ({{ " + collection + "|length }})", level=2)
    _tag(document, "{%p for f in " + collection + " %}")

    # None marks a docxtpl control row, which docxtpl removes; the rows
    # between an if and its endif survive only when the condition holds.
    layout = [
        ("title", None),
        ("What we found", "{{ f.observation }}"),
        ("Why it matters", "{{ f.recommendation }}"),
        (None, "{%tr if f.remediation %}"),
        ("How to fix", "{{ f.remediation }}"),
        (None, "{%tr endif %}"),
        (
            "Evidence",
            "{{ f.provenance }}{% if f.external_reference %} · "
            "Equivalent check: {{ f.external_reference }}{% endif %}",
        ),
        (None, "{%tr if f.jurisdiction_note %}"),
        ("Regulatory", "{{ f.jurisdiction_note }}"),
        (None, "{%tr endif %}"),
    ]
    table = document.add_table(rows=len(layout), cols=2)
    table.autofit = False
    _borders(table)
    _cell_margins(table, top=80, bottom=80, left=120, right=120)

    for row, (label, value) in zip(table.rows, layout, strict=True):
        row.cells[0].width = Cm(3.4)
        row.cells[1].width = Cm(13.6)
        _keep_row_together(row)
        if label is None:
            _write(row.cells[0], value, size=8)
        elif label != "title":
            _shade(row.cells[0], ZEBRA)
            _write(row.cells[0], label, size=8.5, bold=True, colour=MUTED)
            _write(row.cells[1], value, size=9.5)

    title = table.cell(0, 0).merge(table.cell(0, 1))
    _write(
        title,
        "{% cellbg f.severity_colour %}{{ f.code }}   {{ f.title }}",
        size=10.5,
        bold=True,
        colour="FFFFFF",
    )
    meta = title.add_paragraph()
    run = meta.add_run(
        "{{ f.severity }} severity · {{ f.priority }}"
        "{% if f.effort %} · Effort: {{ f.effort }}{% endif %}"
        "{% if f.user_impact %} · User impact: {{ f.user_impact }}{% endif %}"
    )
    run.font.size = Pt(8.5)
    run.font.color.rgb = _rgb("FFFFFF")

    # Keep a card on one page: a title bar stranded at the foot of a page,
    # with its content overleaf, is the most common thing that makes a
    # generated report look generated.
    for row in table.rows:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.keep_with_next = True

    _spacer(document, 6)
    _tag(document, "{%p endfor %}")
    _tag(document, "{%p endif %}")


# --------------------------------------------------------------------------
# Document
# --------------------------------------------------------------------------


def _styles(document):
    from docx.shared import Pt

    styles = document.styles
    normal = styles["Normal"]
    normal.font.size = Pt(10)
    normal.font.color.rgb = _rgb(INK)
    _set_fonts(normal.element)
    normal.paragraph_format.space_after = Pt(6)
    normal.paragraph_format.line_spacing = 1.15

    for name, size, colour, before, after in (
        ("Heading 1", 18, BRAND_DARK, 18, 8),
        ("Heading 2", 13, BRAND, 14, 6),
        ("Heading 3", 11, INK, 10, 4),
    ):
        style = styles[name]
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = _rgb(colour)
        _set_fonts(style.element)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True


def _page_setup(document):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm, Pt

    section = document.sections[0]
    section.page_height = Cm(29.7)
    section.page_width = Cm(21.0)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.0)
    section.right_margin = Cm(2.0)
    section.header_distance = Cm(1.0)
    section.footer_distance = Cm(1.0)
    # The cover carries no running header or footer.
    section.different_first_page_header_footer = True

    header = section.header.paragraphs[0]
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = header.add_run("{{ customer.name }}  ·  {{ engagement.title }}")
    run.font.size = Pt(8)
    run.font.color.rgb = _rgb(MUTED)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = footer.add_run("{{ report.classification }}  ·  {{ report.reference }}  ·  Page ")
    run.font.size = Pt(8)
    run.font.color.rgb = _rgb(MUTED)
    page = _field(footer, "PAGE")
    page.font.size = Pt(8)
    page.font.color.rgb = _rgb(MUTED)
    run = footer.add_run(" of ")
    run.font.size = Pt(8)
    run.font.color.rgb = _rgb(MUTED)
    total = _field(footer, "NUMPAGES")
    total.font.size = Pt(8)
    total.font.color.rgb = _rgb(MUTED)


def _cover(document):
    from docx.shared import Cm, Pt

    for _ in range(5):
        _spacer(document, 10)

    band = document.add_table(rows=1, cols=1)
    band.autofit = False
    _borders(band, colour=BRAND_DARK, outer=False)
    _cell_margins(band, top=500, bottom=500, left=480, right=480)
    cell = band.rows[0].cells[0]
    cell.width = Cm(17.0)
    _shade(cell, BRAND_DARK)
    _write(cell, "ASSESSMENT REPORT", size=9, bold=True, colour="96C6FA")
    for text, size, bold, colour, before in (
        ("{{ customer.name }}", 28, True, "FFFFFF", 10),
        ("{{ engagement.title }}", 14, False, "CFE4FA", 4),
    ):
        paragraph = cell.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(before)
        paragraph.paragraph_format.space_after = Pt(0)
        run = paragraph.add_run(text)
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = _rgb(colour)

    _spacer(document, 18)

    meta = document.add_table(rows=5, cols=2)
    meta.autofit = False
    _borders(meta)
    _cell_margins(meta, top=60, bottom=60)
    for row, (label, value) in zip(
        meta.rows,
        [
            ("Reference", "{{ report.reference }} · version {{ report.version }}"),
            ("Issued", "{{ report.issued_date }}"),
            ("Evidence collected", "{{ collected_on or '—' }}"),
            (
                "Prepared by",
                "{{ consultant.full_name }}"
                "{% if consultant.job_title %}, {{ consultant.job_title }}{% endif %}",
            ),
            ("Classification", "{{ report.classification }}"),
        ],
        strict=True,
    ):
        row.cells[0].width = Cm(4.0)
        row.cells[1].width = Cm(13.0)
        _write(row.cells[0], label, size=9, bold=True, colour=MUTED)
        _write(row.cells[1], value, size=9.5)

    _spacer(document, 14)
    _tag(document, "{%p if customer_logo %}")
    document.add_paragraph("{{ customer_logo }}")
    _tag(document, "{%p endif %}")
    document.add_page_break()


def build_template_document(path: Path) -> None:
    """Write a docxtpl-compatible .docx implementing the §10 contract."""
    from docx import Document
    from docx.shared import Pt

    document = Document()
    _styles(document)
    _page_setup(document)
    _cover(document)

    # -- Executive summary ---------------------------------------------
    document.add_heading("Executive summary", level=1)
    _tiles(
        document,
        [
            ("{{ overall_score if overall_score is not none else '—' }}", "Overall score", BRAND),
            (
                "{{ overall_verdict or overall_maturity or '—' }}",
                "Verdict",
                BRAND_DARK,
            ),
            ("{{ status_summary.failed }}", "Controls failed", "C50F1F"),
            ("{{ status_summary.passed }}", "Controls passed", "107C10"),
        ],
    )

    # Numbers are template substitutions from collected data (CLAUDE.md rule
    # 10); the prose around them is fixed. Nothing here is generated.
    document.add_paragraph(
        "{{ customer.name }}'s Microsoft environment was assessed by reading its "
        "configuration directly through Microsoft's administrative APIs"
        "{% if collected_on %} on {{ collected_on }}{% endif %}. "
        "{{ control_count }} controls were evaluated: {{ status_summary.failed }} failed "
        "and {{ status_summary.passed }} passed"
        "{% if severity_counts.critical %}, with {{ severity_counts.critical }} critical "
        "failure{{ 's' if severity_counts.critical != 1 }} requiring immediate action"
        "{% endif %}."
    )
    _tag(document, "{%p if narrative.executive_summary %}")
    document.add_paragraph("{{ narrative.executive_summary }}")
    _tag(document, "{%p endif %}")

    # Every control is accounted for (§13.6): scored, referred to the
    # consultant, or explicitly not assessed.
    document.add_heading("Control outcomes", level=3)
    _table(
        document,
        ["Passed", "Failed", "For review", "Not licensed", "Not assessed"],
        [3.4] * 5,
    )
    outcome = document.tables[-1]
    values_row = outcome.add_row()
    for cell, (key, colour) in zip(
        values_row.cells,
        [
            ("passed", "107C10"),
            ("failed", "C50F1F"),
            ("investigate", "BC4B09"),
            ("not_licensed", MUTED),
            ("not_assessed", MUTED),
        ],
        strict=True,
    ):
        _write(cell, "{{ status_summary." + key + " }}", size=14, bold=True, colour=colour)

    document.add_heading("Failures by severity", level=3)
    severity = document.add_table(rows=2, cols=4)
    severity.autofit = False
    _borders(severity, colour="FFFFFF", outer=False)
    _cell_margins(severity, top=90, bottom=90, left=140, right=140)
    for index, (key, label, colour) in enumerate(
        [
            ("critical", "Critical", "8E192E"),
            ("high", "High", "C50F1F"),
            ("medium", "Medium", "BC4B09"),
            ("low", "Low", BRAND),
        ]
    ):
        top = severity.cell(0, index)
        bottom = severity.cell(1, index)
        _shade(top, colour)
        _shade(bottom, colour)
        _write(top, "{{ severity_counts." + key + " }}", size=18, bold=True, colour="FFFFFF")
        _write(bottom, label.upper(), size=7.5, bold=True, colour="FFFFFF")
    _spacer(document, 8)

    # -- Quick wins ----------------------------------------------------
    document.add_heading("Quick wins", level=2)
    _lead(document, "High-risk findings that are low cost to fix and barely noticed by users.")
    _table(
        document,
        ["Control", "Finding", "Action"],
        [2.2, 6.0, 8.8],
        loop="f in quick_wins",
        cells=[
            ("{{ f.code }}", {"bold": True, "size": 9}),
            "{{ f.title }}",
            "{{ f.remediation or f.recommendation }}",
        ],
        empty=(
            "None identified. Each failed control needs either material effort or a "
            "change users will notice; see the roadmap for sequencing."
        ),
    )

    # -- Results -------------------------------------------------------
    document.add_page_break()
    document.add_heading("Assessment results", level=1)
    _table(
        document,
        ["Framework", "Version", "Score", "Verdict"],
        [8.5, 2.0, 2.5, 4.0],
        loop="a in assessments",
        cells=[
            ("{{ a.framework_name }}", {"bold": True}),
            "{{ a.framework_version }}",
            "{{ a.score if a.score is not none else '—' }}",
            "{{ a.verdict or '—' }}",
        ],
        empty="No framework has been scored for this report.",
    )

    document.add_heading("By pillar", level=2)
    _lead(
        document,
        "Weighted score per pillar. Open counts controls for review, not licensed or "
        "not assessed; they are excluded from the score.",
    )
    _table(
        document,
        ["Pillar", "Score", "Verdict", "Failed", "Passed", "Open"],
        [6.6, 1.8, 2.8, 1.9, 1.9, 2.0],
        loop="p in pillars",
        cells=[
            ("{{ p.name }}", {"bold": True}),
            "{{ p.score if p.score is not none else '—' }}",
            "{{ p.verdict or '—' }}",
            ("{{ p.failed }}", {"colour": "C50F1F", "bold": True}),
            ("{{ p.passed }}", {"colour": "107C10"}),
            ("{{ p.open_questions }}", {"colour": MUTED}),
        ],
        empty="No pillars were in scope.",
    )

    # -- Findings ------------------------------------------------------
    document.add_heading("Findings", level=1)
    _lead(
        document,
        "Failed controls, most severe first. Each traces to an API response listed in Annex A.",
    )
    _table(
        document,
        ["Severity", "Control", "Finding", "Priority"],
        [2.4, 2.0, 9.6, 3.0],
        loop="f in findings_critical + findings_high + findings_medium + findings_low",
        cells=[
            (
                "{% cellbg f.severity_colour %}{{ f.severity }}",
                {"bold": True, "colour": "FFFFFF", "size": 8.5},
            ),
            ("{{ f.code }}", {"bold": True, "size": 9}),
            "{{ f.title }}",
            ("{{ f.priority }}", {"size": 8.5, "colour": MUTED}),
        ],
        empty="No control failed.",
    )
    for collection, heading in [
        ("findings_critical", "Critical"),
        ("findings_high", "High"),
        ("findings_medium", "Medium"),
        ("findings_low", "Low"),
    ]:
        _finding_cards(document, collection, heading)

    # -- Investigate ---------------------------------------------------
    document.add_heading("Items for consultant review", level=2)
    _lead(
        document,
        "The APIs show these facts but cannot judge them: a third-party SIEM, say, "
        "or onboarding done outside Intune. Each is excluded from the score until a "
        "consultant records a conclusion.",
    )
    _table(
        document,
        ["Control", "Finding", "What the APIs show"],
        [2.2, 5.8, 9.0],
        loop="f in findings_investigate",
        cells=[("{{ f.code }}", {"bold": True, "size": 9}), "{{ f.title }}", "{{ f.observation }}"],
        empty="None. Every collected control reached a conclusion.",
    )

    # -- Roadmap -------------------------------------------------------
    document.add_page_break()
    document.add_heading("Roadmap", level=1)
    _lead(
        document,
        "Failed controls sequenced by priority. Each item is complete when the "
        "control passes on re-assessment.",
    )
    _tag(document, "{%p for phase in roadmap %}")
    document.add_heading("Phase {{ phase.number }}: {{ phase.label }} ({{ phase.timeframe }})", 2)
    # phase['items'], not phase.items: see the module docstring.
    _table(
        document,
        ["Severity", "Control", "Action"],
        [2.4, 4.6, 10.0],
        loop="item in phase['items']",
        cells=[
            (
                "{% cellbg item.severity_colour %}{{ item.severity }}",
                {"bold": True, "colour": "FFFFFF", "size": 8.5},
            ),
            ("{{ item.code }} {{ item.control }}", {"bold": True, "size": 9}),
            "{{ item.action }}",
        ],
    )
    _tag(document, "{%p endfor %}")
    _tag(document, "{%p if not roadmap %}")
    _muted(document, "No remediation is required: no control failed.")
    _tag(document, "{%p endif %}")

    # -- Scope and method ----------------------------------------------
    document.add_heading("Scope and method", level=1)
    _tag(document, "{%p if narrative.scope_note %}")
    document.add_paragraph("{{ narrative.scope_note }}")
    _tag(document, "{%p endif %}")
    document.add_paragraph("{{ methodology_note }}")
    _tag(document, "{%p for d in disclosures %}")
    disclosure = document.add_paragraph()
    run = disclosure.add_run("{{ d }}")
    run.font.italic = True
    run.font.size = Pt(9.5)
    _tag(document, "{%p endfor %}")
    _tag(document, "{%p if narrative.conclusion %}")
    document.add_heading("Conclusion", level=2)
    document.add_paragraph("{{ narrative.conclusion }}")
    _tag(document, "{%p endif %}")

    # -- Annexes -------------------------------------------------------
    # Not decoration. §1.3 requires every finding to trace to an API response
    # at a known timestamp; §5.8 requires conflicts to be visible.
    document.add_page_break()
    document.add_heading("Annex A: Evidence log", level=1)
    _lead(
        document,
        "Every finding in this report traces to an API response captured at the time shown.",
    )
    _table(
        document,
        ["Control", "Provenance", "Collected", "Source"],
        [1.9, 4.3, 3.6, 7.2],
        loop="e in evidence_log",
        cells=[
            ("{{ e.control }}", {"bold": True, "size": 9}),
            ("{{ e.source }}", {"size": 8.5}),
            ("{{ e.collected }}", {"size": 8.5}),
            (
                "{{ e.endpoint }}{% if e.stated_by %} (stated by {{ e.stated_by }}){% endif %}",
                {"size": 8.5, "colour": MUTED},
            ),
        ],
        empty="No evidence is attached to the findings in this report.",
    )

    document.add_heading("Annex B: Data quality", level=1)
    _lead(
        document,
        "Where two sources disagreed, the conflict is recorded rather than silently resolved.",
    )
    _table(
        document,
        ["Issue", "Values observed", "Severity"],
        [8.0, 6.5, 2.5],
        loop="q in quality_flags",
        cells=["{{ q.description }}", ("{{ q.values }}", {"size": 8.5}), "{{ q.severity }}"],
        empty="No conflicts between sources were detected.",
    )

    document.add_heading("Annex C: Coverage", level=1)
    _lead(
        document,
        "Controls that could not be scored are listed here. Absence from the "
        "findings does not mean a control was found compliant.",
    )
    document.add_heading("Not licensed", level=2)
    _lead(
        document,
        "The tenant does not hold the licence these controls depend on, so the "
        "capability is absent rather than misconfigured. Excluded from the score.",
    )
    _table(
        document,
        ["Control", "Finding", "Requires"],
        [2.2, 8.8, 6.0],
        loop="f in findings_not_licensed",
        cells=[
            ("{{ f.code }}", {"bold": True, "size": 9}),
            "{{ f.title }}",
            "{{ f.minimum_licence }}",
        ],
        empty="None. Every control's licence prerequisite is held.",
    )
    document.add_heading("Not assessed", level=2)
    _lead(
        document,
        "The evidence these controls depend on could not be collected. The "
        "collection run records the reason for each.",
    )
    _table(
        document,
        ["Control", "Finding", "Pillar"],
        [2.2, 9.8, 5.0],
        loop="f in findings_not_assessed",
        cells=[("{{ f.code }}", {"bold": True, "size": 9}), "{{ f.title }}", "{{ f.pillar }}"],
        empty="None. Evidence was collected for every control in scope.",
    )

    # -- Jurisdiction ---------------------------------------------------
    # Which law was considered and how recently anyone checked it. A report
    # citing a repealed or misread provision loses exactly the buyers it
    # targets (§15), so verification status is printed, not implied.
    document.add_heading("Annex D: Jurisdiction ({{ jurisdiction.country }})", level=1)
    document.add_heading("Legislation considered", level=2)
    _table(
        document,
        ["Instrument", "Regulator", "Verification"],
        [8.5, 5.0, 3.5],
        loop="r in jurisdiction.regulations",
        cells=[
            "{{ r.full_title }}",
            ("{{ r.regulator }}", {"size": 9}),
            (
                "{{ r.status }}{% if r.last_verified %} ({{ r.last_verified }}){% endif %}",
                {"size": 8.5, "colour": MUTED},
            ),
        ],
        empty="No legislation is recorded for this jurisdiction.",
    )
    document.add_heading("Obligations applied to findings", level=2)
    _table(
        document,
        ["Control", "Obligation", "Citation"],
        [4.5, 9.0, 3.5],
        loop="o in jurisdiction.applied",
        cells=[
            ("{{ o.control }} {{ o.control_name }}", {"bold": True, "size": 9}),
            "{{ o.obligation }}{% if o.is_mandatory %} (mandatory){% endif %}",
            ("{{ o.citation }}", {"size": 9}),
        ],
        empty="No verified obligation applies to the findings in this report.",
    )
    _tag(document, "{%p if jurisdiction.pending_count %}")
    _muted(
        document,
        "{{ jurisdiction.pending_count }} further potential obligations are awaiting "
        "legal verification and were not applied.",
    )
    _tag(document, "{%p endif %}")

    document.save(str(path))


class Command(BaseCommand):
    help = "Create a default report template so reports can be generated."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Rebuild the generated template even if it already exists.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        from apps.accounts.models import User
        from apps.reporting.models import ReportTemplate

        existing = ReportTemplate.objects.filter(name=GENERATED_NAME).first()
        if existing and not options["force"]:
            self.stdout.write(
                self.style.WARNING(f"'{GENERATED_NAME}' already exists. Use --force to rebuild it.")
            )
            return

        media_root = Path(settings.MEDIA_ROOT) / "report_templates"
        media_root.mkdir(parents=True, exist_ok=True)
        path = media_root / "cps-default-template.docx"
        build_template_document(path)

        owner = User.objects.filter(is_superuser=True).first() or User.objects.first()
        if owner is None:
            self.stdout.write(self.style.ERROR("No user exists to own the template."))
            return

        template = existing or ReportTemplate(name=GENERATED_NAME, uploaded_by=owner)
        template.kind = "assessment"
        template.uploaded_by = owner
        # Default only if nothing else has claimed it: an uploaded CPS template
        # should win the moment it exists.
        template.is_default = (
            not ReportTemplate.objects.exclude(name=GENERATED_NAME).filter(is_default=True).exists()
        )
        with path.open("rb") as handle:
            template.docx_file.save("cps-default-template.docx", File(handle), save=False)
        template.save()

        self.stdout.write(
            self.style.SUCCESS(
                f"'{GENERATED_NAME}' ready ({'default' if template.is_default else 'not default'})."
            )
        )
        self.stdout.write(
            "  Unbranded by design. Upload the CPS template when it exists and mark "
            "it default; this one stays as a reference for the §10 placeholders."
        )
