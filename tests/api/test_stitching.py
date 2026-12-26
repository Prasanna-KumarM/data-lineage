import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT

sys.path.insert(0, str(ROOT / "src" / "api"))

from lineage_api.lineage_graph import build_target_graph
from lineage_api.app import create_app
from lineage_api.projects import ProjectRegistry
from lineage_api.stitching import stitch_graph, summarize_stitched_column
from lineage_api.target_catalog import summarize_target, target_definitions


@pytest.fixture()
def stitch_outputs(tmp_path):
    data = json.loads((Path(__file__).parent / "fixtures" / "stitching_sample.json").read_text())
    for project, exported in data.items():
        path = tmp_path / project / "lineage.db"
        path.parent.mkdir()
        with sqlite3.connect(path) as conn:
            for name, ddl in exported["schema"]:
                conn.execute(ddl)
            for name, block in exported["tables"].items():
                columns = ','.join('"' + field + '"' for field in block["columns"])
                marks = ','.join('?' for field in block["columns"])
                conn.executemany(f'INSERT INTO "{name}" ({columns}) VALUES ({marks})', block["rows"])
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    return tmp_path


def sample_graph(outputs):
    with sqlite3.connect(outputs / "GP_CLO" / "lineage.db") as conn:
        conn.row_factory = sqlite3.Row
        target = next(item for item in target_definitions(conn, "GP_CLO") if item["object_name"] == "PAR_ACCOUNTING_ENTRIES")
        column = summarize_target(conn, "GP_CLO", target["object_id"])["columns"][0]
        return column, build_target_graph(conn, "GP_CLO", target["object_id"], column["column_id"])


def test_upstream_intermediates_are_scoped_to_each_bridge():
    from lineage_api.stitching import _namespace, graph_order

    def upstream(first, second):
        return {
            'nodes': [{'node_id': 'target', 'role': 'target'},
                      {'node_id': first, 'role': 'intermediate'},
                      {'node_id': second, 'role': 'intermediate'},
                      {'node_id': 'leaf', 'role': 'source'}],
            'edges': [{'edge_id': 'one', 'from_node': 'target', 'to_node': first},
                      {'edge_id': 'two', 'from_node': first, 'to_node': second},
                      {'edge_id': 'three', 'from_node': second, 'to_node': 'leaf'}],
        }

    first_nodes, first_edges = _namespace(upstream('A', 'B'), 'UPSTREAM', 'bridge-one')
    second_nodes, second_edges = _namespace(upstream('B', 'A'), 'UPSTREAM', 'bridge-two')
    nodes = {node['node_id']: node for node in [*first_nodes, *second_nodes]}
    graph = {'nodes': list(nodes.values()), 'edges': [*first_edges, *second_edges]}
    assert len(graph_order(graph)) == len(nodes)
    assert len(nodes) == 7
    assert sum(node['role'] == 'source' for node in nodes.values()) == 1


@pytest.mark.parametrize('column_name', ['AMOUNT', 'FR_EFFECTIVE_YIELD', 'HEDGE_ID', 'STRUCTURE_ID'])
def test_gp_aaa_stitching_keeps_repeated_processing_stages_acyclic(column_name):
    from lineage_api.db import open_readonly
    from lineage_api.stitching import graph_order
    from lineage_api.target_catalog import list_target_columns

    outputs = ROOT / 'outputs'
    if not all((outputs / project / 'lineage.db').is_file() for project in ('GP_AAA', 'SP_AAA')):
        pytest.skip('AAA lineage databases are not available')
    conn = open_readonly(outputs / 'GP_AAA' / 'lineage.db')
    try:
        target = next(target for target in target_definitions(conn, 'GP_AAA')
                      if target['object_name'] == 'PAR_TRADE_BALANCES')
        column = next(column for column in list_target_columns(conn, 'GP_AAA', target['object_id'])
                      if column['column_name'] == column_name)
        local = build_target_graph(conn, 'GP_AAA', target['object_id'], column['column_id'])
        stitched = stitch_graph(local, ProjectRegistry(outputs), {
            'upstream_project': 'SP_AAA', 'bridge_tables': ['AR_PAR_AAA_EVENTS', 'CM_PAR_AAA_BALANCES'],
        })
        assert stitched['warnings'] == []
        assert stitched['stitched_projects'] == ['GP_AAA', 'SP_AAA']
        assert len(graph_order(stitched)) == len(stitched['nodes'])
        assert any(edge['project'] == 'SP_AAA' for edge in stitched['edges'])
        original = next(column for column in summarize_target(conn, 'GP_AAA', target['object_id'])['columns']
                if column['column_name'] == column_name)
        summary = summarize_stitched_column(original, stitched)
        assert summary['paths']
        assert any(source['project'] == 'SP_AAA' for source in summary['sources'])
    finally:
        conn.close()


def test_real_sample_composes_both_bridges_without_extra_hops(stitch_outputs):
    column, local = sample_graph(stitch_outputs)
    graph = stitch_graph(local, ProjectRegistry(stitch_outputs), {
        "upstream_project": "SP_CLO", "bridge_tables": ["AR_PAR_LOAN_EVENTS"],
    })
    assert not graph["warnings"]
    assert graph["stitched_projects"] == ["GP_CLO", "SP_CLO"]
    staging = [node for node in graph["nodes"] if node.get("bridge_status") == "stitched"]
    assert {node["column_name"] for node in staging} == {"CONTRACT_ID", "TECH_REF"}
    assert all(node["role"] == "intermediate" for node in staging)
    result = summarize_stitched_column(column, graph)
    assert sorted(len(path["route"]) for path in result["paths"]) == [1, 2, 3]
    assert result["source_count"] == 3
    assert result["hops_min"] == 1 and result["hops_max"] == 3
    assert sum(source["route_count"] for source in result["sources"]) == 3
    source = next(source for source in result["sources"] if source["column_name"] == "AEF_OFFER_ID")
    assert source["project"] == "SP_CLO"
    assert source["route"][0]["bridge_project"] == "SP_CLO"
    assert len({edge["edge_id"] for edge in graph["edges"]}) == len(graph["edges"])


def test_missing_upstream_retains_visible_unresolved_bridges(stitch_outputs):
    column, local = sample_graph(stitch_outputs)
    graph = stitch_graph(local, ProjectRegistry(stitch_outputs), {
        "upstream_project": "MISSING", "bridge_tables": ["AR_PAR_LOAN_EVENTS"],
    })
    assert graph["warnings"]
    assert sum(node.get("bridge_status") == "unresolved" for node in graph["nodes"]) == 2
    assert summarize_stitched_column(column, graph)["hops_max"] == 1


def stitched_client(outputs, upstream="SP_CLO", reverse=False):
    catalog = outputs / "catalog.csv"
    catalog.write_text(
        "project,upstream_project,bridge_tables\n"
        f"GP_CLO,{upstream},AR_PAR_LOAN_EVENTS\n"
        + ("SP_CLO,GP_CLO,PAR_ACCOUNTING_ENTRIES\n" if reverse else "")
    )
    return TestClient(create_app(outputs_dir=str(outputs), catalog_path=str(catalog)))


def ui_target(client):
    target = next(item for item in client.get("/targets", params={"project": "GP_CLO"}).json() if item["object_name"] == "PAR_ACCOUNTING_ENTRIES")
    summary = client.get(f"/targets/{target['object_id']}/summary", params={"project": "GP_CLO"})
    assert summary.status_code == 200, summary.text
    column = summary.json()["columns"][0]
    return target, summary.json(), column


def test_summary_graph_and_details_share_cross_project_provenance(stitch_outputs):
    client = stitched_client(stitch_outputs)
    target, summary, column = ui_target(client)
    assert summary["stitching_enabled"] and not summary["warnings"]
    assert sorted(len(path["route"]) for path in column["paths"]) == [1, 2, 3]
    source = next(source for source in column["sources"] if source["column_name"] == "AEF_OFFER_ID")
    detail = client.get(f"/steps/{source['leaf_step_id']}", headers={"X-Lineage-Project": source["project"]})
    assert detail.status_code == 200
    assert detail.json()["source"]["column_name"] == "AEF_OFFER_ID"
    self_source = next(source for source in column["sources"] if source["object_name"] == "PAR_ACCOUNTING_ENTRIES")
    own_detail = client.get(f"/steps/{self_source['leaf_step_id']}", headers={"X-Lineage-Project": self_source["project"]})
    assert own_detail.status_code == 200
    assert len(own_detail.json()["contributors"]) == 2
    graph = client.get("/lineage/graph", params={"project": "GP_CLO", "object_id": target["object_id"], "column_id": column["column_id"]})
    assert graph.status_code == 200
    assert graph.json()["totals"]["hops_max"] == 3
    assert {edge["project"] for edge in graph.json()["edges"]} == {"GP_CLO", "SP_CLO"}


def test_project_cycle_and_missing_provider_are_reported(stitch_outputs):
    _, summary, column = ui_target(stitched_client(stitch_outputs, reverse=True))
    assert "cycle" in summary["warnings"][0]
    assert column["hops_max"] == 1
    _, summary, column = ui_target(stitched_client(stitch_outputs, upstream="MISSING"))
    assert "unavailable" in summary["warnings"][0]
    assert sum(source["bridge_status"] == "unresolved" for source in column["sources"]) == 2


def test_upstream_replacement_is_not_hidden_by_local_summary_cache(stitch_outputs):
    client = stitched_client(stitch_outputs)
    ui_target(client)
    with sqlite3.connect(stitch_outputs / "SP_CLO" / "lineage.db") as conn:
        conn.execute("UPDATE business_lineage_step SET source_column_name='REFRESHED_SOURCE' WHERE source_column_name='AEF_OFFER_ID'")
    _, _, column = ui_target(client)
    assert any(source["column_name"] == "REFRESHED_SOURCE" for source in column["sources"])


def test_unconfigured_projects_keep_project_local_results(stitch_outputs):
    client = TestClient(create_app(outputs_dir=str(stitch_outputs), catalog_path=str(stitch_outputs / "absent.csv")))
    _, summary, column = ui_target(client)
    assert not summary.get("stitching_enabled")
    assert column["hops_max"] == 1


def test_ambiguous_upstream_target_is_not_chosen_silently(stitch_outputs):
    with sqlite3.connect(stitch_outputs / "SP_CLO" / "lineage.db") as conn:
        conn.execute("""INSERT INTO component
            SELECT 'AMBIGUOUS_TARGET', business_process_id, 'AMBIGUOUS_BLOCK', component_type,
                   component_name, is_active, is_visible, referenced_element_type, referenced_element_name, 'OTHER_SCOPE'
            FROM component WHERE component_type='AptitudeServiceTarget' LIMIT 1""")
    _, summary, column = ui_target(stitched_client(stitch_outputs))
    assert len(summary["warnings"]) == 2
    assert all("ambiguous" in warning for warning in summary["warnings"])
    assert column["hops_max"] == 1
    assert sum(source["bridge_status"] == "unresolved" for source in column["sources"]) == 2


def test_excel_uses_the_same_stitched_routes_as_summary(stitch_outputs):
    import io
    from openpyxl import load_workbook

    client = stitched_client(stitch_outputs)
    target, summary, column = ui_target(client)
    assert column["hops_max"] == 3
    response = client.get(f"/targets/{target['object_id']}/export.xlsx", params={"project": "GP_CLO"})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    assert book["Steps"].max_row == 7
    assert max(row[3] for row in book["Steps"].iter_rows(min_row=2, values_only=True)) == 3
    assert book["Summary"].max_row == 4
    assert {(row[2], row[3]) for row in book["Summary"].iter_rows(min_row=2, values_only=True)} == {
        (source["object_name"], source["column_name"]) for source in column["sources"]
    }
    expected_paths = []
    for path in column["paths"]:
        value = f"PAR_ACCOUNTING_ENTRIES.{column['column_name']}"
        for step in path["route"]:
            value += f" ← {step['endpoint']}"
        expected_paths.append(value)
    assert [row[6] for row in book["Summary"].iter_rows(min_row=2, values_only=True)] == expected_paths
    steps = list(book["Steps"].iter_rows(min_row=2, values_only=True))
    assert [cell.value for cell in book["Steps"][1]][-1] == "Project"
    assert sum(row[-1] == "SP_CLO" for row in steps) == 3
    assert sum(row[-1] == "GP_CLO" for row in steps) == 3


def test_stitched_export_resolves_fpl_feeds_and_description_in_source_database(stitch_outputs):
    import io
    from openpyxl import load_workbook

    with sqlite3.connect(stitch_outputs / "SP_CLO" / "lineage.db") as upstream:
        column_id, object_id = upstream.execute(
            "SELECT column_id,object_id FROM canonical_column WHERE column_name='AEF_OFFER_ID'"
        ).fetchone()
        source_object = upstream.execute("SELECT * FROM canonical_object WHERE object_id=?", (object_id,)).fetchone()
        source_column = upstream.execute("SELECT * FROM canonical_column WHERE column_id=?", (column_id,)).fetchone()
        upstream.execute(
            """INSERT INTO data_model_column_mapping (column_id,business_description,mapping_status)
               VALUES (?,?,'MATCHED')""", (column_id, "Upstream description.\nSecond paragraph."),
        )
        upstream.executemany(
            """INSERT INTO fpl_source_file_mapping
               (par_source,par_table_name,par_processing_unit,portal_delivery_set,fpl_table_name,source_file_name,match_status)
               VALUES ('CLO','AR_CLO_ACCOUNTING_EVENTS',?,'CLO_EOD','FPL_EVENTS',?,'EXACT')""",
            [(unit, f"SOURCE_{unit}.*\\.txt") for unit in range(1, 5)],
        )
        upstream.execute("""CREATE TABLE fpl_view_column_mapping (
            mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
            portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
            expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
        )""")
        upstream.executemany("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (f"mapping-{unit}", "CLO", "AR_CLO_ACCOUNTING_EVENTS", unit, "VIEW", column_id,
             "FPL_EVENTS", f"source_{unit}", None, "DIRECT", "MATCHED", 1, 1)
            for unit in range(1, 5)
        ])
    with sqlite3.connect(stitch_outputs / "GP_CLO" / "lineage.db") as downstream:
        downstream.execute("INSERT INTO canonical_object VALUES (?,?,?,?)", source_object)
        downstream.execute("INSERT INTO canonical_column VALUES (?,?,?,?,?,?)", source_column)
        downstream.execute(
            """INSERT INTO data_model_column_mapping (column_id,business_description,mapping_status)
               VALUES (?,'WRONG PROJECT DESCRIPTION','MATCHED')""", (column_id,),
        )
        downstream.execute(
            """INSERT INTO fpl_source_file_mapping
               (par_source,par_table_name,par_processing_unit,portal_delivery_set,source_file_name,match_status)
               VALUES ('CLO','AR_CLO_ACCOUNTING_EVENTS',1,'WRONG_DELIVERY','wrong.txt','EXACT')"""
        )
        downstream.execute("""CREATE TABLE fpl_view_column_mapping (
            mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
            portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
            expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
        )""")
        downstream.execute("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            "wrong", "CLO", "AR_CLO_ACCOUNTING_EVENTS", 1, "VIEW", column_id,
            "WRONG_TABLE", "wrong_column", None, "DIRECT", "MATCHED", 1, 1,
        ))
    client = stitched_client(stitch_outputs)
    target, _, _ = ui_target(client)
    response = client.get(f"/targets/{target['object_id']}/export.xlsx", params={"project": "GP_CLO"})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    for name in ("Summary", "Mappings"):
        sheet = book[name]
        headers = [cell.value for cell in sheet[1]]
        row = next(row for row in sheet.iter_rows(min_row=2) if row[3].value == "AEF_OFFER_ID")
        assert row[headers.index("Source project")].value == "SP_CLO"
        assert row[headers.index("FPL Delivery set")].value == "CLO_EOD"
        assert row[headers.index("Source File Name")].value.splitlines() == [f"SOURCE_{unit}.*\\.txt" for unit in range(1, 5)]
        description = row[headers.index("Source Business Description")]
        assert description.value == "Upstream description.\nSecond paragraph."
        assert description.alignment.wrap_text
        assert sheet.row_dimensions[row[0].row].height >= 75
        if name == "Summary":
            assert row[headers.index("FPL mappings")].value.splitlines() == [
                f"FPL_EVENTS_Not available.source_{unit} ( SOURCE_{unit}.*\\.txt )"
                for unit in range(1, 5)
            ]
    sheet = book["FPL details"]
    headers = [cell.value for cell in sheet[1]]
    rows = [dict(zip(headers, row)) for row in sheet.iter_rows(min_row=2, values_only=True) if row[3] == "AEF_OFFER_ID"]
    assert len(rows) == 4
    for unit, row in enumerate(rows, start=1):
        assert row["Source project"] == "SP_CLO"
        assert row["FPL interface ID"] == "CLO_EOD"
        assert row["FPL column"] == f"source_{unit}"
        assert row["Input file pattern"] == f"SOURCE_{unit}.*\\.txt"


def test_unresolved_stitching_warning_is_preserved_in_workbook(stitch_outputs):
    import io
    from openpyxl import load_workbook

    client = stitched_client(stitch_outputs, upstream="MISSING")
    target, summary, _ = ui_target(client)
    response = client.get(f"/targets/{target['object_id']}/export.xlsx", params={"project": "GP_CLO"})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content))
    warnings = [row[1] for row in book["How to read"].values if row[0] == "Stitching warning"]
    assert warnings == summary["warnings"]
    paths = [str(row[6]) for row in book["Summary"].iter_rows(min_row=2, values_only=True)]
    assert any("AR_PAR_LOAN_EVENTS.CONTRACT_ID" in path for path in paths)
    assert all("staging" not in path.lower() for path in paths)


@pytest.mark.parametrize("enabled", [False, True])
def test_stitched_lookup_visibility_changes_path_only(stitch_outputs, enabled):
    import io
    from openpyxl import load_workbook

    with sqlite3.connect(stitch_outputs / "SP_CLO" / "lineage.db") as conn:
        conn.execute("""UPDATE business_lineage_step SET relation_type='ENRICHMENT_LOOKUP',
            traversal_path='LOOKUP_REFERENCE_PATH',driving_expression='LOOKUP_CONDITION',result_expression='LOOKUP_RESULT'
            WHERE source_column_name='AEF_OFFER_ID'""")
    client = stitched_client(stitch_outputs)
    target, _, _ = ui_target(client)
    response = client.get(f"/targets/{target['object_id']}/export.xlsx", params={"project": "GP_CLO", "show_lookup_drivers": str(enabled).lower()})
    assert response.status_code == 200
    book = load_workbook(io.BytesIO(response.content), rich_text=True)
    row = next(row for row in book["Summary"].iter_rows(min_row=2, values_only=True) if row[3] == "AEF_OFFER_ID")
    assert ("(Lookup)" in str(row[6])) is enabled
    assert str(row[6]).endswith("AEF_OFFER_ID") is enabled
    assert "AR_PAR_LOAN_EVENTS.CONTRACT_ID" in str(row[6])
    assert "Staging · GP_CLO → SP_CLO" not in str(row[6])
    lookup = next(row for row in book["Steps"].iter_rows(min_row=2, values_only=True) if row[4].endswith('AEF_OFFER_ID'))
    assert lookup[9:12] == ('LOOKUP_CONDITION', 'LOOKUP_RESULT', 'LOOKUP_REFERENCE_PATH')
    assert lookup[-1] == 'SP_CLO'
    assert book["Steps"].max_row == 7


def test_export_path_limit_is_independent_of_ui_preview(stitch_outputs):
    column, _ = sample_graph(stitch_outputs)
    graph = {
        "project": "GP_CLO",
        "nodes": [{"node_id": "target", "role": "target"}],
        "edges": [],
    }
    for index in range(105):
        graph["nodes"].append({"node_id": str(index), "role": "source", "object_name": "SOURCE", "column_name": str(index)})
        graph["edges"].append({"from_node": "target", "to_node": str(index), "step_ids": [str(index)], "relation_type": "EXPLICIT_INATTR"})
    preview = summarize_stitched_column(column, graph)
    exported = summarize_stitched_column(column, graph, path_limit=None)
    assert len(preview["paths"]) == 100
    assert len(exported["paths"]) == 105
    assert sum(source["route_count"] for source in exported["sources"]) == 105


def test_stitched_mappings_keep_separate_conditions_for_same_source(stitch_outputs):
    import io
    from openpyxl import load_workbook
    from lineage_api.export import build_table_workbook

    column, local = sample_graph(stitch_outputs)
    graph = stitch_graph(local, ProjectRegistry(stitch_outputs), {
        "upstream_project": "SP_CLO", "bridge_tables": ["AR_PAR_LOAN_EVENTS"],
    })
    composed = summarize_stitched_column(column, graph)
    source = next(source for source in composed["sources"] if source["object_name"] == "PAR_ACCOUNTING_ENTRIES")
    cases = [dict(source, condition=condition, result_expression="OUTPUT") for condition in ("WHEN_A", "ELSE")]
    composed.update(sources=cases, paths=cases)
    with sqlite3.connect(stitch_outputs / "GP_CLO" / "lineage.db") as conn:
        book = load_workbook(io.BytesIO(build_table_workbook(
            conn, "GP_CLO", "PAR_ACCOUNTING_ENTRIES", {"columns": [composed], "stitching_enabled": True},
        )))
    mappings = list(book["Mappings"].iter_rows(min_row=2, values_only=True))
    assert len(mappings) == 2
    assert [row[-2:] for row in mappings] == [("WHEN_A", "OUTPUT"), ("ELSE", "OUTPUT")]


def test_reconverging_upstream_paths_do_not_duplicate_shared_mapping(stitch_outputs, monkeypatch):
    def upstream_graph(conn, project, object_id, column_id):
        return {
            "has_lineage": True,
            "nodes": [
                {"node_id": "target", "role": "target"},
                {"node_id": "shared", "role": "intermediate", "object_name": "SHARED_SOURCE", "column_name": "VALUE"},
                {"node_id": "leaf", "role": "source", "object_name": "ULTIMATE", "column_name": "VALUE", "kind": "column"},
            ],
            "edges": [
                {"edge_id": f"input-{column_id}", "from_node": "target", "to_node": "shared",
                 "relation_id": f"input-{column_id}", "relation_type": "EXPLICIT_INATTR", "step_ids": [f"input-{column_id}"]},
                {"edge_id": f"shared-{column_id}", "from_node": "shared", "to_node": "leaf",
                 "relation_id": "SHARED_MAPPING", "relation_type": "EXPLICIT_INATTR", "step_ids": [f"shared-{column_id}"]},
            ],
        }

    monkeypatch.setattr("lineage_api.stitching.build_target_graph", upstream_graph)
    column, local = sample_graph(stitch_outputs)
    graph = stitch_graph(local, ProjectRegistry(stitch_outputs), {
        "upstream_project": "SP_CLO", "bridge_tables": ["AR_PAR_LOAN_EVENTS"],
    })
    shared = [edge for edge in graph["edges"] if edge["relation_id"] == "SHARED_MAPPING"]
    assert len(shared) == 1 and len(shared[0]["step_ids"]) == 2
    result = summarize_stitched_column(column, graph)
    terminal = next(source for source in result["sources"] if source["object_name"] == "ULTIMATE")
    assert terminal["route_count"] == 2
    assert sorted(len(path["route"]) for path in result["paths"]) == [1, 3, 3]