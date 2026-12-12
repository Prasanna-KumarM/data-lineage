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


def test_normalized_tfs_feeds_in_details_and_workbook(tmp_path):
    import shutil

    original = ROOT / "outputs" / "SP_TFS_TIP" / "lineage.db"
    if not original.is_file():
        pytest.skip("SP_TFS_TIP lineage DB is not available")
    database = tmp_path / "lineage.db"
    shutil.copy(original, database)
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(row) for row in conn.execute("""
            SELECT m.mapping_id,m.par_column_id,m.par_column_name,m.fpl_source_column,m.expression,
                   m.mapping_kind,m.mapping_status,m.output_ordinal,f.*
            FROM fpl_view_column_mapping m JOIN fpl_source_file_mapping f
              ON f.par_source=m.par_source AND f.par_table_name=m.par_table_name
              AND f.par_processing_unit=m.par_processing_unit
            WHERE (m.par_table_name='CM_TIP_FINANCING' AND m.par_column_name='MASTER_REFERENCE_ID')
               OR (m.par_table_name='CM_TIP_MASTER' AND m.par_column_name='BOOK_CODE')
            ORDER BY m.par_table_name,f.par_processing_unit
        """)]
        if len(rows) != 8:
            pytest.skip("The eight local TFS sample mappings are not available")
        conn.executescript("""
            DROP TABLE fpl_view_column_mapping;
            DROP TABLE fpl_source_file_mapping;
            CREATE TABLE fpl_loader_mapping (
                fpl_loader_mapping_id INTEGER PRIMARY KEY, par_source TEXT, par_table_name TEXT,
                par_processing_unit INTEGER, portal_delivery_set TEXT, portal_view_name TEXT, match_status TEXT
            );
            CREATE TABLE fpl_source_file_mapping (
                fpl_source_mapping_id INTEGER PRIMARY KEY, fpl_loader_mapping_id INTEGER, branch_index INTEGER,
                fpl_source_reference TEXT, fpl_table_name TEXT, fpl_table_version TEXT, source_file_name TEXT,
                match_status TEXT
            );
            CREATE TABLE fpl_view_column_mapping (
                mapping_id TEXT PRIMARY KEY, fpl_loader_mapping_id INTEGER, fpl_source_mapping_id INTEGER,
                par_column_id TEXT, fpl_source_column TEXT, expression TEXT, mapping_kind TEXT,
                mapping_status TEXT, output_ordinal INTEGER
            );
        """)
        for index, row in enumerate(rows, start=1):
            conn.execute("INSERT INTO fpl_loader_mapping VALUES (?,?,?,?,?,?,?)", (
                index, row["par_source"], row["par_table_name"], row["par_processing_unit"],
                row["portal_delivery_set"], row["portal_view_name"], row["match_status"],
            ))
            conn.execute("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?,?,?,?,?)", (
                index, index, 1, row["fpl_source_reference"], row["fpl_table_name"],
                row["fpl_table_version"], row["source_file_name"], row["match_status"],
            ))
            conn.execute("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?)", (
                row["mapping_id"], index, index, row["par_column_id"], row["fpl_source_column"],
                row["expression"], row["mapping_kind"], row["mapping_status"], row["output_ordinal"],
            ))
    client = TestClient(create_app(str(database)))
    project = {"project": "SP_TFS_TIP"}
    target = next(item for item in client.get("/targets", params=project).json()
                  if item["object_name"] == "PAR_GFRS_TFS_TRADES")
    object_id = target["object_id"]
    summary = client.get(f"/targets/{object_id}/summary", params=project).json()
    source_columns = {(item["object_name"], item["column_name"]): item
                      for column in summary["columns"] for item in column["sources"]}
    book_response = client.get(f"/targets/{object_id}/export.xlsx", params=project)
    assert book_response.status_code == 200
    book = load_workbook(io.BytesIO(book_response.content))
    headers = [cell.value for cell in book["Summary"][1]]
    for object_name, column_name in [("CM_TIP_FINANCING", "MASTER_REFERENCE_ID"), ("CM_TIP_MASTER", "BOOK_CODE")]:
        source = source_columns[(object_name, column_name)]
        detail_response = client.get(f"/steps/{source['leaf_step_id']}", params=project)
        assert detail_response.status_code == 200
        detail = detail_response.json()
        expected = [row for row in rows if row["par_table_name"] == object_name]
        assert len(detail["fpl_source_feeds"]) == len(detail["fpl_source_column_mappings"]) == 4
        for mapping, original_row in zip(detail["fpl_source_column_mappings"], expected, strict=True):
            assert (mapping["fpl_table_name"], mapping["fpl_table_version"], mapping["source_file_name"]) == (
                original_row["fpl_table_name"], original_row["fpl_table_version"], original_row["source_file_name"],
            )
        summary_row = next(row for row in book["Summary"].iter_rows(min_row=2, values_only=True)
                           if row[2:4] == (object_name, column_name))
        lines = summary_row[headers.index("FPL mappings")].splitlines()
        assert lines == [f"{row['fpl_table_name']}_{row['fpl_table_version']}.{row['fpl_source_column']} ( {row['source_file_name']} )"
                         for row in expected]
        detail_sheet = book["FPL details"]
        detail_headers = [cell.value for cell in detail_sheet[1]]
        detail_rows = [dict(zip(detail_headers, row)) for row in detail_sheet.iter_rows(min_row=2, values_only=True)
                       if row[2:4] == (object_name, column_name)]
        assert len(detail_rows) == 4
        for result, original_row in zip(detail_rows, expected, strict=True):
            assert (result["FPL interface ID"], result["FPL table"], result["FPL table version"],
                    result["FPL column"], result["Input file pattern"], result["Feed status"]) == (
                original_row["portal_delivery_set"], original_row["fpl_table_name"],
                original_row["fpl_table_version"], original_row["fpl_source_column"],
                original_row["source_file_name"], original_row["match_status"],
            )


def test_workbook_rows_match_the_summary(sp_clo_client):
    object_id = _target_id(sp_clo_client, "CM_PAR_LOAN_TRADES")
    summary = sp_clo_client.get(f"/targets/{object_id}/summary", params={"project": "SP_CLO"}).json()
    wb = _book(sp_clo_client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    assert wb.sheetnames == ["Summary", "Mappings", "FPL details", "Steps", "How to read"]

    mappings = [[c.value for c in row] for row in wb["Mappings"].iter_rows(min_row=2)]
    assert [c.value for c in wb["Mappings"][1]] == [
        "Target object", "Target column", "Source object", "Source column", "FPL Delivery set", "Source File Name",
        "Source Business Description",
    ]
    assert len(mappings) == len({tuple(r) for r in mappings})
    assert len(mappings) == sum(len(c["sources"]) for c in summary["columns"] if c["sources"])
    assert [r for r in mappings if r[1] == "FDK_MT"] == [
        ["CM_PAR_LOAN_TRADES", "FDK_MT", "CM_CLO_OFFER", "OFR_HTCS_BOOK_CODE", None, None, None],
        ["CM_PAR_LOAN_TRADES", "FDK_MT", "CM_CLO_OFFER", "OFR_HTC_BOOK_CODE", None, None, None],
        ["CM_PAR_LOAN_TRADES", "FDK_MT", "CM_CLO_OFFER", "OFR_HTS_BOOK_CODE", None, None, None],
    ]

    sheet = wb["Summary"]
    headers = [c.value for c in sheet[1]]
    assert headers == [
        "Target object", "Target column", "Source object", "Source column", "Expression", "Result", "Path",
        "FPL Delivery set", "Source File Name", "FPL mappings",
        "Source Business Description",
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

    with sqlite3.connect(project_db) as conn:
        conn.execute("""CREATE TABLE fpl_view_column_mapping (
            mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
            portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
            expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
        )""")
        conn.executemany("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (f"mapping-{unit}", "TIP", "CM_CLO_OFFER", unit, f"FPL_V_CLO_{unit}", detail["source"]["column_id"],
             f"CLO_OFFER_{unit}", f"fpl_column_{unit}", "UPPER(value)" if unit == 2 else None,
             "EXPRESSION" if unit == 2 else "DIRECT", "MATCHED", unit, 1)
            for unit in range(1, 5)
        ] + [
            ("extra-branch", "TIP", "CM_CLO_OFFER", 2, "FPL_V_CLO_2", detail["source"]["column_id"],
             "owner.OTHER_BRANCH_2@db", "another_column", "=UPPER(value)", "EXPRESSION", "MATCHED", 8, 1),
            ("unmatched", "OTHER", "CM_CLO_OFFER", 1, "VIEW", detail["source"]["column_id"],
             "OTHER_TABLE", None, None, None, "UNRESOLVED", None, None),
        ])

    book = _book(client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    sheet = book["FPL details"]
    headers = [cell.value for cell in sheet[1]]
    details = [dict(zip(headers, row)) for row in sheet.iter_rows(min_row=2, values_only=True)
               if row[1] == "FDK_MT" and row[3] == source["column_name"]]
    assert len(details) == 6
    for unit in range(1, 5):
        row = next(item for item in details if item["FPL column"] == f"fpl_column_{unit}")
        assert row["FPL interface ID"] == f"CLO_{unit}_EOD"
        assert row["FPL table"] == f"CLO_OFFER_{unit}"
        assert row["FPL table version"] == "2"
        assert row["FPL column"] == f"fpl_column_{unit}"
        assert row["Input file pattern"] == f"CLO_{unit}_.*\\.txt"
        assert row["Feed status"] == "EXACT"
        assert row["Mapping status"] == "MATCHED"
        assert row["Branch"] == unit
    extra = next(item for item in details if item["FPL column"] == "another_column")
    assert extra["FPL interface ID"] == "CLO_2_EOD"
    assert extra["FPL table"] == "OTHER_BRANCH"
    assert extra["FPL table version"] == "2"
    assert extra["Input file pattern"] is None
    assert extra["Expression"] == "=UPPER(value)"
    expression_cell = next(row[-1] for row in sheet.iter_rows(min_row=2) if row[8].value == "another_column")
    assert expression_cell.data_type == "s"
    unmatched = next(item for item in details if item["Mapping status"] == "UNRESOLVED")
    assert unmatched["FPL interface ID"] is None
    assert unmatched["FPL table"] == "OTHER_TABLE"
    assert unmatched["Input file pattern"] is None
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
    summary_sheet = book["Summary"]
    summary_headers = [cell.value for cell in summary_sheet[1]]
    mapping_index = summary_headers.index("FPL mappings")
    mapped_row = next(row for row in summary_sheet.iter_rows(min_row=2)
                      if row[1].value == "FDK_MT" and row[3].value == source["column_name"])
    lines = mapped_row[mapping_index].value.splitlines()
    assert lines == [
        "CLO_OFFER_1_2.fpl_column_1 ( CLO_1_.*\\.txt )",
        "CLO_OFFER_2_2.fpl_column_2 ( CLO_2_.*\\.txt )",
        "OTHER_BRANCH_2.another_column ( Not available )",
        "CLO_OFFER_3_2.fpl_column_3 ( CLO_3_.*\\.txt )",
        "CLO_OFFER_4_2.fpl_column_4 ( CLO_4_.*\\.txt )",
        "OTHER_TABLE_Not available.Not available ( Not available )",
    ]
    assert mapped_row[mapping_index].alignment.wrap_text
    assert summary_sheet.row_dimensions[mapped_row[0].row].height >= 90
    other_row = next(row for row in summary_sheet.iter_rows(min_row=2)
                     if row[1].value == "FDK_MT" and row[3].value != source["column_name"])
    assert "CLO_OFFER_1_2.Not available ( CLO_1_.*\\.txt )" in other_row[mapping_index].value
    assert "fpl_column_1" not in other_row[mapping_index].value


def test_fpl_multi_branch_export_preserves_zone_table_version_and_file():
    from lineage_api.export import build_table_workbook
    from lineage_api.fpl_source_mapping import source_file_feeds

    with sqlite3.connect(":memory:") as conn:
        conn.executescript("""
            CREATE TABLE fpl_source_file_mapping (
                par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER, portal_delivery_set TEXT,
                portal_view_name TEXT, fpl_table_name TEXT, fpl_table_version TEXT, source_file_name TEXT,
                match_status TEXT
            );
            CREATE TABLE fpl_view_column_mapping (
                mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
                portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
                expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
            );
        """)
        for zone in range(1, 5):
            conn.execute("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?,?,?,?,?,?)", (
                "TIP", "SRC", zone, f"ZONE_{zone}", "VIEW", None, None, None, "UNSUPPORTED_VIEW",
            ))
            for branch in range(1, 5):
                table = f"TIP_ZONE{zone}_SOURCE{branch}"
                filename = f"zone{zone}_source{branch}.txt"
                conn.execute("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?,?,?,?,?,?)", (
                    "TIP", f"CATALOG_{zone}_{branch}", zone, f"ZONE_{zone}", "OTHER_VIEW",
                    table, str(branch), filename, "EXACT",
                ))
                conn.execute("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    f"mapping-{zone}-{branch}", "TIP", "SRC", zone, "VIEW", "source-column",
                    f"owner.{table}_{branch}@db", "master_reference_id", "master_reference_id",
                    "DIRECT", "MATCHED", branch, 1,
                ))
        source = {
            "object_name": "SRC", "column_name": "MASTER_REF", "column_id": "source-column",
            "condition": None, "result_expression": None, "route": [],
            "fpl_feeds": source_file_feeds(conn, "SRC"),
        }
        summary = {"columns": [{"column_name": "TARGET_COL", "sources": [source], "paths": [source]}]}
        book = load_workbook(io.BytesIO(build_table_workbook(conn, "TIP", "TARGET", summary)))
    details = list(book["FPL details"].iter_rows(min_row=2, values_only=True))
    assert len(details) == 16
    lines = book["Summary"]["J2"].value.splitlines()
    assert len(lines) == 16
    for zone in range(1, 5):
        for branch in range(1, 5):
            table = f"TIP_ZONE{zone}_SOURCE{branch}"
            filename = f"zone{zone}_source{branch}.txt"
            row = next(row for row in details if row[6] == table)
            assert row[5:11] == (f"ZONE_{zone}", table, str(branch), "master_reference_id", None, "UNSUPPORTED_VIEW")
            assert f"{table}_{branch}.master_reference_id ( Not available )" in lines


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


@pytest.mark.parametrize("grouped_target", [False, True])
@pytest.mark.parametrize("mapping_status", ["MATCHED", "MISSING", "AMBIGUOUS", "UNRESOLVED"])
def test_business_descriptions_use_exact_column_ids_and_preserve_lines(tmp_path, grouped_target, mapping_status):
    import shutil

    database = tmp_path / "lineage.db"
    shutil.copy(ROOT / "outputs" / "SP_CLO" / "lineage.db", database)
    source_description = "Source first line.\n\n" + "Long business explanation. " * 12
    target_description = "Target first line.\nTarget second line."
    with sqlite3.connect(database) as conn:
        source_id = conn.execute(
            """SELECT c.column_id FROM canonical_column c JOIN canonical_object o ON o.object_id=c.object_id
               WHERE o.object_name='CM_CLO_OFFER' AND c.column_name='OFR_HTCS_BOOK_CODE'"""
        ).fetchone()[0]
        target_ids = [row[0] for row in conn.execute(
            """SELECT c.column_id FROM canonical_column c JOIN canonical_object o ON o.object_id=c.object_id
               WHERE o.object_name='CM_PAR_LOAN_TRADES' AND c.column_name='FDK_MT'"""
        )]
        conn.execute("""CREATE TABLE data_model_column_mapping (
            column_id TEXT PRIMARY KEY REFERENCES canonical_column(column_id),
            business_description TEXT, mapping_status TEXT NOT NULL)""")
        conn.execute(
            "INSERT INTO data_model_column_mapping VALUES (?,?,?)",
            (source_id, source_description if mapping_status == "MATCHED" else None, mapping_status),
        )
        conn.executemany(
            "INSERT INTO data_model_column_mapping VALUES (?,?,?)",
            [(column_id, target_description, "MATCHED") for column_id in target_ids],
        )
    client = TestClient(create_app(str(database)))
    object_id = _target_id(client, "CM_PAR_LOAN_TRADES")
    summary = client.get(f"/targets/{object_id}/summary", params={"project": "SP_CLO"}).json()
    column = next(column for column in summary["columns"] if column["column_name"] == "FDK_MT")
    source = next(source for source in column["sources"] if source["column_name"] == "OFR_HTCS_BOOK_CODE")
    detail = client.get(f"/steps/{source['leaf_step_id']}", params={"project": "SP_CLO"}).json()
    expected_source = source_description if mapping_status == "MATCHED" else None
    assert detail["source"]["business_description"] == expected_source
    assert detail["target"]["business_description"] is None
    if grouped_target:
        book = _book(client.get(f"/targets/{object_id}/export.xlsx", params={"project": "SP_CLO"}))
    else:
        from lineage_api.export import build_table_workbook
        from lineage_api.summary import summarize_table

        with sqlite3.connect(database) as conn:
            conn.row_factory = sqlite3.Row
            physical_id = conn.execute(
                "SELECT object_id FROM canonical_column WHERE column_id=?", (target_ids[0],)
            ).fetchone()[0]
            physical_summary = summarize_table(conn, "SP_CLO", physical_id)
            book = load_workbook(io.BytesIO(build_table_workbook(
                conn, "SP_CLO", "CM_PAR_LOAN_TRADES", physical_summary,
            )))
    for name in ("Summary", "Mappings"):
        sheet = book[name]
        assert "Target Business Description" not in [cell.value for cell in sheet[1]]
        rows = [row for row in sheet.iter_rows(min_row=2) if row[1].value == "FDK_MT"]
        source_row = next(row for row in rows if row[3].value == "OFR_HTCS_BOOK_CODE")
        assert source_row[-1].value == expected_source
        assert source_row[-1].alignment.wrap_text
        if expected_source:
            assert sheet.row_dimensions[source_row[0].row].height >= 45
        other_rows = [row for row in rows if row[3].value != "OFR_HTCS_BOOK_CODE"]
        assert other_rows and all(row[-1].value is None for row in other_rows)
