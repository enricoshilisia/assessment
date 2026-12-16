"""Excel export of a collection run.

Assertions locate content rather than assuming coordinates. The workbook is a
designed document — title blocks, section headers, a left gutter — and hard
coding "row 1, column A" makes every restyling look like a regression.
"""

from io import BytesIO

import pytest
from openpyxl import load_workbook

from apps.collectors.models import CollectionRun, CollectorResult, DataQualityFlag, ResultStatus
from apps.reporting.exports import build_run_workbook, run_workbook_filename


@pytest.fixture
def run_with_results(db, tenant, admin_user):
    run = CollectionRun.objects.create(tenant=tenant, triggered_by=admin_user)
    CollectorResult.objects.create(
        run=run,
        collector_key="entra.mfa_coverage",
        service="graph",
        auth_tier="a",
        status=ResultStatus.OK,
        duration_ms=5729,
        payload={
            "total_users": 250,
            "coverage_pct": 39.0,
            "admins_without_mfa": 3,
            "nested_ignored": {"a": 1},
            "empty_ignored": [],
        },
    )
    CollectorResult.objects.create(
        run=run,
        collector_key="azure.storage_replication",
        service="azure_arm",
        auth_tier="a",
        status=ResultStatus.OK,
        duration_ms=108,
        payload={
            "total_accounts": 2,
            "cross_border_replicated": 1,
            "accounts": [
                {"name": "sa1", "location": "southafricanorth", "sku": "Standard_GRS"},
                {"name": "sa2", "location": "westeurope", "sku": "Standard_LRS"},
            ],
        },
    )
    CollectorResult.objects.create(
        run=run,
        collector_key="purview.dlp_policies",
        service="exchange_compliance",
        auth_tier="b",
        status=ResultStatus.UNAUTHORISED,
        error_detail="Tier B requires the certificate in Key Vault.",
    )
    run.finalise()
    return run


def _load(run):
    workbook = build_run_workbook(run)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return load_workbook(buffer)


def _cells(ws):
    """Every non-empty cell value on a sheet, as strings."""
    return [str(cell.value) for row in ws.iter_rows() for cell in row if cell.value is not None]


def _table(ws, first_header: str):
    """Locate a table by its first header and return (headers, rows)."""
    for row in ws.iter_rows():
        for cell in row:
            if str(cell.value).strip() == first_header:
                header_row, column = cell.row, cell.column
                headers, index = [], column
                while ws.cell(row=header_row, column=index).value is not None:
                    headers.append(str(ws.cell(row=header_row, column=index).value))
                    index += 1
                rows = []
                line = header_row + 1
                while ws.cell(row=line, column=column).value is not None:
                    rows.append(
                        [
                            ws.cell(row=line, column=column + offset).value
                            for offset in range(len(headers))
                        ]
                    )
                    line += 1
                return headers, rows
    raise AssertionError(f"No table starting with header {first_header!r} on {ws.title}")


# --------------------------------------------------------------------------


def test_workbook_has_the_core_sheets(run_with_results):
    wb = _load(run_with_results)
    assert "Summary" in wb.sheetnames
    assert "Collectors" in wb.sheetnames
    assert "Key facts" in wb.sheetnames


def test_summary_identifies_the_customer_and_run(run_with_results):
    values = _cells(_load(run_with_results)["Summary"])
    assert run_with_results.tenant.customer.name in values
    assert run_with_results.tenant.tenant_id in values


def test_summary_warns_that_collectors_did_not_run(run_with_results):
    """A gap must never read as assessed and clean."""
    text = " ".join(_cells(_load(run_with_results)["Summary"]))
    assert "did not run" in text
    assert "not assessed and found clean" in text


def test_summary_states_it_is_not_a_client_deliverable(run_with_results):
    text = " ".join(_cells(_load(run_with_results)["Summary"]))
    assert "Not a client deliverable" in text


def test_every_collector_appears_including_failures(run_with_results):
    headers, rows = _table(_load(run_with_results)["Collectors"], "Collector")
    assert headers[:4] == ["Collector", "Service", "Tier", "Status"]

    keys = {row[0] for row in rows}
    assert keys == {
        "entra.mfa_coverage",
        "azure.storage_replication",
        "purview.dlp_policies",
    }
    unauthorised = next(r for r in rows if r[0] == "purview.dlp_policies")
    assert "Unauthorised" in unauthorised[3]
    assert "Key Vault" in unauthorised[5]


def test_key_facts_holds_scalars_only(run_with_results):
    values = _cells(_load(run_with_results)["Key facts"])
    assert "Coverage pct" in values
    assert "39.0" in values
    assert "Cross border replicated" in values
    # Nested structures belong on their own sheet, not crushed into a cell.
    assert "Nested ignored" not in values
    assert "Accounts" not in values
    # An empty list is already summarised by its count; a blank row says nothing.
    assert "Empty ignored" not in values


def test_key_facts_groups_by_collector(run_with_results):
    values = _cells(_load(run_with_results)["Key facts"])
    assert "entra.mfa_coverage" in values
    assert "azure.storage_replication" in values


def test_list_of_dicts_becomes_its_own_sheet(run_with_results):
    wb = _load(run_with_results)
    sheet = next(n for n in wb.sheetnames if "accounts" in n)
    headers, rows = _table(wb[sheet], "Name")

    # Identity columns lead, then alphabetical — not first-seen order, since
    # JSONB does not preserve key order between SQLite and PostgreSQL.
    assert headers == ["Name", "Location", "Sku"]
    by_name = {row[0]: row for row in rows}
    assert by_name["sa1"][headers.index("Sku")] == "Standard_GRS"
    assert by_name["sa1"][headers.index("Location")] == "southafricanorth"


def test_column_order_is_stable_regardless_of_key_order():
    from apps.collectors.presentation import table_columns

    a = table_columns([{"name": "x", "location": "y", "sku": "z"}])
    b = table_columns([{"sku": "z", "name": "x", "location": "y"}])
    assert a == b == ["name", "location", "sku"]


def test_columns_are_unioned_across_non_uniform_rows():
    from apps.collectors.presentation import table_columns

    assert table_columns([{"name": "a"}, {"name": "b", "extra": 1}]) == ["name", "extra"]


def test_data_quality_flags_are_exported(run_with_results):
    DataQualityFlag.objects.create(
        run=run_with_results,
        description="SharePoint site count differs between sources.",
        values={"a": 0, "b": 200},
        severity="warning",
    )
    wb = _load(run_with_results)
    assert "Data quality" in wb.sheetnames
    _, rows = _table(wb["Data quality"], "Severity")
    assert any("SharePoint" in str(row[1]) for row in rows)


def test_sheets_are_styled_rather_than_default(run_with_results):
    """Cheap guard that the design survives: gridlines off, dark header."""
    ws = _load(run_with_results)["Collectors"]
    assert ws.sheet_view.showGridLines is False
    for row in ws.iter_rows():
        for cell in row:
            if str(cell.value) == "Collector":
                assert cell.fill.fgColor.rgb.endswith("0F1E2E")
                assert cell.font.bold is True
                return
    raise AssertionError("header cell not found")


def test_sheet_names_stay_within_the_excel_limit(run_with_results):
    for name in _load(run_with_results).sheetnames:
        assert len(name) <= 31, name
        assert not set(name) & set("[]:*?/\\"), name


def test_filename_identifies_customer_and_run(run_with_results):
    name = run_workbook_filename(run_with_results)
    assert name.endswith(".xlsx")
    assert f"run{run_with_results.pk}" in name


@pytest.mark.django_db
def test_export_endpoint_returns_a_spreadsheet(client, admin_user, run_with_results):
    client.force_login(admin_user)
    response = client.get(f"/collections/{run_with_results.pk}/export.xlsx")
    assert response.status_code == 200
    assert "spreadsheetml" in response["Content-Type"]
    assert "attachment;" in response["Content-Disposition"]


@pytest.mark.django_db
def test_scoped_rerun_narrows_to_services_that_worked(client, admin_user, run_with_results):
    from apps.connections.models import TenantConsent

    TenantConsent.objects.create(
        tenant=run_with_results.tenant,
        tenant_guid=run_with_results.tenant.tenant_id,
        requested_by=admin_user,
        is_active=True,
    )
    client.force_login(admin_user)
    response = client.post(f"/collections/{run_with_results.pk}/rerun/")

    assert response.status_code == 302
    new_run = CollectionRun.objects.exclude(pk=run_with_results.pk).latest("created_at")
    # exchange_compliance failed last time and is excluded.
    assert set(new_run.scope["services"]) == {"graph", "azure_arm"}
