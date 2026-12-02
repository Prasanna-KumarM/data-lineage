import io
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from conftest import ROOT

import sys
sys.path.insert(0, str(ROOT / "src" / "api"))

from lineage_api.app import create_app  # noqa: E402


@pytest.fixture()
def sp_clo_client():
    path = ROOT / "outputs" / "SP_CLO" / "lineage.db"
    if not path.is_file():
        pytest.skip("SP_CLO lineage DB is not available")
    return TestClient(create_app(str(path)))


def _book(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="SP_CLO_CM_PAR_LOAN_TRADES_lineage.xlsx"' in response.headers["content-disposition"]
    return load_workbook(io.BytesIO(response.content))


def _target_id(client, name):
    targets = client.get("/targets", params={"project": "SP_CLO"}).json()
    return next(t["object_id"] for t in targets if t["object_name"] == name)


def test_workbook_rows_match_the_summary(sp_clo_client):
    object_id = _target_id(sp_clo_client, "CM_PAR_LOAN_TRADES")
    summary = sp_clo_client.get(f"/targets/{object_id}/summary", params={"project": "SP_CLO"}).json()
    wb = _book(sp_clo_client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    assert wb.sheetnames == ["Summary", "Mappings", "Steps", "How to read"]

    mappings = [[c.value for c in row] for row in wb["Mappings"].iter_rows(min_row=2)]
    assert [c.value for c in wb["Mappings"][1]] == [
        "Target object", "Target column", "Source object", "Source column", "FPL Delivery set", "Source File Name",
    ]
    assert len(mappings) == len({tuple(r) for r in mappings})
    assert len(mappings) == sum(len(c["sources"]) for c in summary["columns"] if c["sources"])
    assert [r for r in mappings if r[1] == "FDK_MT"] == [
        ["CM_PAR_LOAN_TRADES", "FDK_MT", "CM_CLO_OFFER", "OFR_HTCS_BOOK_CODE", None, None],
        ["CM_PAR_LOAN_TRADES", "FDK_MT", "CM_CLO_OFFER", "OFR_HTC_BOOK_CODE", None, None],
        ["CM_PAR_LOAN_TRADES", "FDK_MT", "CM_CLO_OFFER", "OFR_HTS_BOOK_CODE", None, None],
    ]

    sheet = wb["Summary"]
    headers = [c.value for c in sheet[1]]
    assert headers == [
        "Target object", "Target column", "Source object", "Source column", "Expression", "Result", "Path",
        "FPL Delivery set", "Source File Name",
    ]
    rows = [[c.value for c in row] for row in sheet.iter_rows(min_row=2)]
    assert len(rows) == sum(max(1, sum(s["route_count"] for s in c["sources"])) for c in summary["columns"])
    assert len({r[0] for r in rows}) == 1
    assert sorted({r[1] for r in rows}) == sorted(c["column_name"] for c in summary["columns"])

    fdk = [r for r in rows if r[1] == "FDK_MT"]
    assert len(fdk) == len(next(c for c in summary["columns"] if c["column_name"] == "FDK_MT")["sources"]) == 3
    assert {(r[2], r[3]) for r in fdk} == {
        ("CM_CLO_OFFER", "OFR_HTCS_BOOK_CODE"),
        ("CM_CLO_OFFER", "OFR_HTC_BOOK_CODE"),
        ("CM_CLO_OFFER", "OFR_HTS_BOOK_CODE"),
    }
    # The path starts at the target column and ends at the row's ultimate source.
    assert all(r[6].startswith("CM_PAR_LOAN_TRADES.FDK_MT ← ") for r in fdk)
    assert all(r[6].endswith(f"{r[2]}.{r[3]}") for r in fdk)

    steps = [[c.value for c in row] for row in wb["Steps"].iter_rows(min_row=2)]
    assert [c.value for c in wb["Steps"][1]] == ["Target table", "Target column", "Ultimate source", "Hop", "From", "To", "Mapping kind", "Component", "Business process", "EXPR (driving)", "OUTPUT (result)", "Traversal path"]
    # Business process is populated on every Steps row.
    assert all(r[8] for r in steps)
    assert len(steps) == sum(len(p["route"]) for c in summary["columns"] for p in c["paths"])
    fdk_steps = [r for r in steps if r[1] == "FDK_MT" and r[2] == "CM_CLO_OFFER.OFR_HTCS_BOOK_CODE"]
    assert [r[3] for r in fdk_steps] == list(range(1, len(fdk_steps) + 1))
    assert fdk_steps[0][5] == "CM_PAR_LOAN_TRADES.FDK_MT"
    assert fdk_steps[-1][4] == "CM_CLO_OFFER.OFR_HTCS_BOOK_CODE"
    for step, nxt in zip(fdk_steps, fdk_steps[1:]):
        assert step[4] == nxt[5]


def test_columns_without_lineage_appear_once_with_a_note(tmp_path):
    import shutil

    copy = tmp_path / "lineage.db"
    shutil.copy(ROOT / "outputs" / "SP_CLO" / "lineage.db", copy)
    conn = sqlite3.connect(copy)
    obj = conn.execute("SELECT object_id FROM canonical_object WHERE object_name='CM_PAR_LOAN_TRADES'").fetchone()[0]
    conn.execute(
        "INSERT INTO canonical_column (column_id, object_id, column_name, declared_type, is_declared, is_inferred)"
        " VALUES ('COL_orphan_xl', ?, 'AAA_NO_LINEAGE', NULL, 0, 1)",
        (obj,),
    )
    conn.commit()
    conn.close()
    client = TestClient(create_app(str(copy)))
    object_id = _target_id(client, "CM_PAR_LOAN_TRADES")
    wb = _book(client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    sheet = wb["Summary"]
    orphan = [row for row in sheet.iter_rows(min_row=2, values_only=True) if row[1] == "AAA_NO_LINEAGE"]
    assert len(orphan) == 1
    assert "No lineage" in orphan[0]


def test_legend_sheet_carries_traceability(sp_clo_client):
    object_id = _target_id(sp_clo_client, "CM_PAR_LOAN_TRADES")
    wb = _book(sp_clo_client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    legend = [tuple(r) for r in wb["How to read"].iter_rows(values_only=True) if r[0]]
    assert ("Project", "SP_CLO") in legend
    assert any(r[0] == "Database" and r[1] == "lineage.db" for r in legend)
    assert any(r[0] == "Extracted at" and r[1] for r in legend)
    assert any(r[0] == "Lookup" and "enrichment lookup" in r[1] for r in legend)
    assert any(r[0] == "EXPR" and "condition" in r[1] for r in legend)
    assert any(r[0] == "Ultimate source" and r[1] for r in legend)


@pytest.mark.parametrize("enabled", [None, False, True])
def test_lookup_driver_export_format_is_opt_in(sp_clo_client, enabled):
    object_name = "CM_PAR_LOAN_TRADES"
    object_id = _target_id(sp_clo_client, object_name)
    summary = sp_clo_client.get(f"/targets/{object_id}/summary", params={"project": "SP_CLO"}).json()
    params = {"project": "SP_CLO"}
    if enabled is not None:
        params["show_lookup_drivers"] = str(enabled).lower()
    response = sp_clo_client.get(f"/targets/{object_id}/export.xlsx", params=params)
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content), rich_text=True)
    expected = [
        (column, path)
        for column in summary["columns"]
        for path in (column["paths"] or [None])
    ]
    lookup_count = 0
    for row, (column, path) in zip(book["Summary"].iter_rows(min_row=2), expected, strict=True):
        if path is None:
            continue
        route = path["route"]
        target = f"{object_name}.{column['column_name']}"
        if not enabled:
            assert row[6].value == " ← ".join([target, *(step["endpoint"] for step in route)])
            continue
        parts = [target]
        for step in route:
            if step["relation_type"] == "ENRICHMENT_LOOKUP":
                parts.append("(Lookup)")
                lookup_count += 1
            parts.append(step["endpoint"])
        assert str(row[6].value) == " ← ".join(parts)
        lookup_index = next((index for index, step in enumerate(route) if step["relation_type"] == "ENRICHMENT_LOOKUP"), -1)
        blocks = {block.text: block for block in row[6].value if not isinstance(block, str)}
        assert blocks[target].font.color.rgb == "001D4ED8"
        if lookup_index > 0:
            assert blocks[route[lookup_index - 1]["endpoint"]].font.color.rgb == "000E7490"
        if lookup_index >= 0:
            assert blocks["(Lookup)"].font.color.rgb == "007B4B12"
            for step in route[lookup_index:]:
                assert blocks[step["endpoint"]].font.color.rgb == "008A5A16"
        else:
            assert blocks[route[-1]["endpoint"]].font.color.rgb == "000E7490"
    if enabled:
        assert lookup_count > 0
    legacy = _book(sp_clo_client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    for name in ("Mappings", "Steps"):
        assert list(book[name].values) == list(legacy[name].values)


def test_fpl_feeds_are_shown_in_source_details_and_both_workbook_sheets(tmp_path):
    import shutil

    outputs = tmp_path / "outputs"
    project_db = outputs / "SP_CLO" / "lineage.db"
    project_db.parent.mkdir(parents=True)
    shutil.copy(ROOT / "outputs" / "SP_CLO" / "lineage.db", project_db)
    mapping_db = outputs / "FPL" / "lineage.db"
    mapping_db.parent.mkdir(parents=True)
    with sqlite3.connect(mapping_db) as conn:
        conn.execute("""CREATE TABLE fpl_source_file_mapping (
            par_source TEXT NOT NULL, par_table_name TEXT NOT NULL, par_processing_unit INTEGER NOT NULL,
            portal_delivery_set TEXT, portal_view_name TEXT, fpl_source_reference TEXT,
            fpl_table_name TEXT, fpl_table_version TEXT, matched_table_in TEXT, alias_used TEXT,
            source_file_name TEXT, source_system TEXT, match_status TEXT NOT NULL,
            workbook_row_numbers_json TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (par_source, par_table_name, par_processing_unit))""")
        conn.executemany(
            """INSERT INTO fpl_source_file_mapping
               (par_source, par_table_name, par_processing_unit, portal_delivery_set,
                portal_view_name, fpl_table_name, fpl_table_version, source_file_name, match_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                ("TIP", "CM_CLO_OFFER", unit, f"CLO_{unit}_EOD", f"FPL_V_CLO_{unit}",
                 f"CLO_OFFER_{unit}", "2", f"CLO_{unit}_.*\\.txt", "EXACT")
                for unit in range(1, 5)
            ],
        )

    client = TestClient(create_app(outputs_dir=str(outputs)))
    object_id = _target_id(client, "CM_PAR_LOAN_TRADES")
    summary = client.get(f"/targets/{object_id}/summary", params={"project": "SP_CLO"}).json()
    fdk = next(column for column in summary["columns"] if column["column_name"] == "FDK_MT")
    source = next(source for source in fdk["sources"] if source["object_name"] == "CM_CLO_OFFER")

    detail = client.get(f"/steps/{source['leaf_step_id']}", params={"project": "SP_CLO"}).json()
    assert [feed["delivery_set"] for feed in detail["fpl_source_feeds"]] == [f"CLO_{unit}_EOD" for unit in range(1, 5)]
    assert all(feed["match_status"] == "EXACT" for feed in detail["fpl_source_feeds"])

    book = _book(client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    mappings = [row for row in book["Mappings"].iter_rows(min_row=2, values_only=True) if row[1] == "FDK_MT"]
    assert len(mappings) == 3
    expected_delivery_sets = [f"CLO_{unit}_EOD" for unit in range(1, 5)]
    expected_source_files = [f"CLO_{unit}_.*\\.txt" for unit in range(1, 5)]
    for row in mappings:
        assert row[4].splitlines() == expected_delivery_sets
        assert row[5].splitlines() == expected_source_files
    summary_rows = [
        row for row in book["Summary"].iter_rows(min_row=2, values_only=True)
        if row[2] == "CM_CLO_OFFER"
    ]
    assert summary_rows
    assert all(row[7].splitlines() == expected_delivery_sets for row in summary_rows)
    assert all(row[8].splitlines() == expected_source_files for row in summary_rows)


@pytest.mark.parametrize("enabled", [False, True])
def test_steps_preserve_stored_lookup_traversal_paths(sp_clo_client, enabled):
    object_name = "CM_PAR_LOAN_TRADES"
    object_id = _target_id(sp_clo_client, object_name)
    book = _book(sp_clo_client.get(
        f"/targets/{object_id}/export.xlsx",
        params={"project": "SP_CLO", "show_lookup_drivers": str(enabled).lower()},
    ))
    with sqlite3.connect(f"file:{ROOT / 'outputs' / 'SP_CLO' / 'lineage.db'}?mode=ro", uri=True) as conn:
        stored = set(conn.execute(
            """SELECT s.root_target_column_name,
                      s.source_object_name || '.' || s.source_column_name,
                      s.target_object_name || '.' || s.target_column_name,
                      s.component_name, s.business_process_name, s.traversal_path
               FROM business_lineage_step s
               JOIN business_process bp ON bp.business_process_id=s.business_process_id
               WHERE bp.project_name='SP_CLO' AND s.root_target_object_name=?
                 AND s.relation_type='ENRICHMENT_LOOKUP'""",
            (object_name,),
        ))
    lookups = [row for row in book["Steps"].iter_rows(min_row=2, values_only=True) if row[6] == "Lookup"]
    assert lookups
    assert any(row[11] for row in lookups)
    for row in lookups:
        assert (row[1], row[4], row[5], row[7], row[8], row[11]) in stored
    other_mappings = [row for row in book["Steps"].iter_rows(min_row=2, values_only=True) if row[6] != "Lookup"]
    assert other_mappings
    assert all(row[11] is None for row in other_mappings)
    assert book["Steps"].column_dimensions["L"].width == 90
    assert book["Steps"]["L2"].alignment.wrap_text
