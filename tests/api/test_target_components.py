import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT

import sys
sys.path.insert(0, str(ROOT / "src" / "api"))

from lineage_api.app import create_app  # noqa: E402
from lineage_api.target_catalog import list_target_columns, summarize_target, target_column_pairs, target_definitions  # noqa: E402
from lineage_api.upstream import get_root_choices  # noqa: E402


@pytest.fixture()
def sp_liq_db():
    path = ROOT / "outputs" / "SP_LIQ" / "lineage.db"
    if not path.is_file():
        pytest.skip("SP_LIQ lineage DB is not available")
    return path


def test_sp_liq_catalog_uses_aptitude_target_components(sp_liq_db):
    client = TestClient(create_app(str(sp_liq_db)))
    response = client.get("/targets", params={"project": "SP_LIQ"})
    assert response.status_code == 200
    targets = response.json()
    assert len(targets) == 11
    assert len({t["object_name"] for t in targets}) == 11
    fee = next(t for t in targets if t["object_name"] == "CM_PAR_FEE_TRADES")
    assert fee["source_project"] == "GP_SHARED"
    assert {p["business_process_name"] for p in fee["business_processes"]} == {
        "CM_LIQ_AMRT_ADMIN_FEE",
        "CM_LIQ_DELAYED_COMP_ITEMS",
        "CM_LIQ_PORTF_ACCRUAL",
        "CM_LIQ_PORTF_COMMIT_SHARE",
    }


@pytest.mark.parametrize('case', ['resolved', 'unresolved', 'ambiguous', 'disconnected', 'different_id', 'cycle'])
def test_invocation_composition_requires_verified_stage_connection(case):
    from lineage_api.graph import InvocationGraph

    conn = sqlite3.connect(':memory:')
    conn.executescript('''
        CREATE TABLE business_process_invocation (
            calling_business_process_id TEXT, referenced_business_process_id TEXT,
            call_component_id TEXT, resolution_status TEXT);
        CREATE TABLE component_connection (
            business_process_id TEXT, from_component_id TEXT, to_component_id TEXT);
    ''')
    conn.execute('INSERT INTO business_process_invocation VALUES (?,?,?,?)',
                 ('caller', 'called', 'call', 'UNRESOLVED' if case == 'unresolved' else 'RESOLVED'))
    if case == 'ambiguous':
        conn.execute("INSERT INTO business_process_invocation VALUES ('other','called','call2','RESOLVED')")
    if case != 'disconnected':
        conn.execute("INSERT INTO component_connection VALUES ('caller','mapping','call')")
    root = {'step_id': 'input', 'business_process_id': 'caller', 'lineage_level': 0,
            'is_terminal': 0, 'source_object_id': 'source', 'source_column_id': 'value',
            'target_object_id': 'target', 'target_column_id': 'amount', 'component_id': 'mapping'}
    final = {'step_id': 'final', 'business_process_id': 'called', 'lineage_level': 0,
             'is_terminal': 0, 'source_object_id': 'interim', 'source_column_id': 'value',
             'target_object_id': 'target', 'target_column_id': 'amount', 'component_id': 'final-mapping'}
    boundary = {**final, 'step_id': 'boundary', 'lineage_level': 1,
                'source_object_id': 'target', 'source_column_id': 'other' if case == 'different_id' else 'amount',
                'target_object_id': 'interim', 'target_column_id': 'value'}
    if case == 'cycle':
        root.update(source_object_id='target', source_column_id='amount')
        conn.execute("INSERT INTO business_process_invocation VALUES ('called','caller','reverse','RESOLVED')")
        conn.execute("INSERT INTO component_connection VALUES ('called','final-mapping','reverse')")
    graph = InvocationGraph([root, final, boundary], conn)
    if case == 'resolved':
        assert graph.root_ids() == ['final']
        assert graph.kids_of(boundary) == ['input']
        assert graph.kids_of(root) == []
        assert graph.bottom_up() == ['input', 'boundary', 'final']
    else:
        assert not graph.composed
        assert graph.root_ids() == ['input', 'final']
    conn.close()


def test_gp_aaa_amount_composes_final_mapping_in_summary_excel_and_navigation():
    import io
    from openpyxl import load_workbook
    from lineage_api.stitching import graph_order

    path = ROOT / 'outputs' / 'GP_AAA' / 'lineage.db'
    if not path.is_file():
        pytest.skip('GP_AAA lineage DB is not available')
    client = TestClient(create_app(str(path)))
    params = {'project': 'GP_AAA'}
    target = next(target for target in client.get('/targets', params=params).json()
                  if target['object_name'] == 'PAR_TRADE_BALANCES')
    summary = client.get(f"/targets/{target['object_id']}/summary", params=params)
    assert summary.status_code == 200
    amount = next(column for column in summary.json()['columns'] if column['column_name'] == 'AMOUNT')
    assert len(amount['paths']) == 10
    assert (amount['hops_min'], amount['hops_max']) == (5, 9)
    assert all(path['route'][0]['component_name'] == 'PAR_TRADE_BALANCES Final mapping'
               for path in amount['paths'])
    assert not any(source['object_name'] == 'PAR_TRADE_BALANCES' and source['column_name'] == 'AMOUNT'
                   for source in amount['sources'])
    assert any(source['object_name'] == 'FSD_CURRENCIES' and source['column_name'] == 'DECIMALS'
               for source in amount['sources'])
    query = {**params, 'object_id': target['object_id'], 'column_id': amount['column_id']}
    roots = client.get('/lineage/upstream', params=query).json()['choices']
    assert len(roots) == 1
    depth = client.get('/lineage/remaining-depth', params={**params, 'step_id': roots[0]['step_id']}).json()
    assert (depth['remaining_hops_min'], depth['remaining_hops_max']) == (4, 8)
    pending = [(roots[0], 1)]
    lengths = []
    while pending:
        step, length = pending.pop()
        children = client.get('/lineage/upstream', params={**params, 'step_id': step['step_id']}).json()['choices']
        if children:
            pending.extend((child, length + 1) for child in children)
        else:
            lengths.append(length)
    assert len(lengths) == 10
    assert (min(lengths), max(lengths)) == (5, 9)
    sources = client.get('/lineage/ultimate-sources', params=query).json()['terminal_sources']
    assert {(source['object_name'], source['column_name']) for source in sources} == {
        (source['object_name'], source['column_name']) for source in amount['sources']}
    graph = client.get('/lineage/graph', params=query).json()
    assert len(graph_order(graph)) == len(graph['nodes'])
    assert graph['totals']['hops_max'] == 9
    response = client.get(f"/targets/{target['object_id']}/export.xlsx", params=params)
    assert response.status_code == 200
    workbook = load_workbook(io.BytesIO(response.content), read_only=True)
    rows = [row for row in workbook['Summary'].iter_rows(min_row=2, values_only=True) if row[1] == 'AMOUNT']
    assert len(rows) == 10
    assert all(row[2:4] != ('PAR_TRADE_BALANCES', 'AMOUNT') for row in rows)
    assert all(str(row[6]).startswith('PAR_TRADE_BALANCES.AMOUNT') for row in rows)


def test_walkthrough_choices_start_only_from_target_owned_business_processes(sp_liq_db):
    client = TestClient(create_app(str(sp_liq_db)))
    target = next(
        t for t in client.get("/targets", params={"project": "SP_LIQ"}).json()
        if t["object_name"] == "CM_PAR_FEE_TRADES"
    )
    summary = client.get(
        f"/targets/{target['object_id']}/summary", params={"project": "SP_LIQ"}
    ).json()
    column = next(c for c in summary["columns"] if c["column_name"] == "CONTRACT_ID")
    response = client.get(
        "/lineage/upstream",
        params={"project": "SP_LIQ", "object_id": target["object_id"], "column_id": column["column_id"]},
    )
    assert response.status_code == 200
    choices = response.json()["choices"]
    assert choices
    allowed = {p["business_process_name"] for p in target["business_processes"]}
    assert {choice["business_process_name"] for choice in choices} <= allowed
    assert len(choices) == 10
    assert "CM_LIQ_DELAYED_COMP_ITEMS" in {choice["business_process_name"] for choice in choices}


def test_summary_and_graph_use_the_target_union_not_an_intermediate_root(sp_liq_db):
    client = TestClient(create_app(str(sp_liq_db)))
    target = next(
        t for t in client.get("/targets", params={"project": "SP_LIQ"}).json()
        if t["object_name"] == "CM_PAR_FEE_TRADES"
    )
    summary = client.get(
        f"/targets/{target['object_id']}/summary", params={"project": "SP_LIQ"}
    ).json()
    assert summary["totals"] == {"columns": 27, "with_lineage": 27}
    contract = next(c for c in summary["columns"] if c["column_name"] == "CONTRACT_ID")
    graph = client.get(
        "/lineage/graph",
        params={"project": "SP_LIQ", "object_id": target["object_id"], "column_id": contract["column_id"]},
    )
    assert graph.status_code == 200
    body = graph.json()
    assert body["nodes"][0]["role"] == "target"
    assert body["nodes"][0]["object_name"] == "CM_PAR_FEE_TRADES"
    assert body["totals"]["sources"] == 4
    assert body["totals"]["edges"] == 26


def test_cm_par_sap_trades_keeps_all_twenty_wip_sap_relations(sp_liq_db):
    conn = sqlite3.connect(f"file:{sp_liq_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    target = next(t for t in target_definitions(conn, "SP_LIQ") if t["object_name"] == "CM_PAR_SAP_TRADES")
    assert len(target["_root_pairs"]) == 2
    columns = list_target_columns(conn, "SP_LIQ", target["object_id"])
    assert len(columns) == 19

    component = conn.execute(
        """SELECT component_id,business_process_id FROM component
           WHERE component_name='CM_LIQ_WIP_SAP Mapping' AND component_type='AptitudeServiceRuleCall'"""
    ).fetchone()
    relation_ids = {
        row[0] for row in conn.execute(
            "SELECT relation_id FROM column_relation WHERE component_id=? AND target_object_id IN (?,?)",
            (component["component_id"], *(root_id for _, root_id in target["_root_pairs"])),
        )
    }
    step_ids = {
        row[0] for row in conn.execute(
            """SELECT relation_id FROM business_lineage_step
               WHERE component_id=? AND business_process_id=? AND lineage_level=0
                 AND root_target_object_name='CM_PAR_SAP_TRADES'""",
            (component["component_id"], component["business_process_id"]),
        )
    }
    assert len(relation_ids) == 20
    assert step_ids == relation_ids

    choices = []
    for column in columns:
        for bp_id, root_id, root_column_id in target_column_pairs(
            conn, "SP_LIQ", target["object_id"], column["column_id"]
        ):
            choices.extend(get_root_choices(conn, "SP_LIQ", root_id, root_column_id, bp_id))
    assert len(choices) == 20
    conn.close()

def test_target_from_directly_invoked_project_is_included_in_selected_project_db(sp_liq_db, tmp_path):
    import shutil

    copy = tmp_path / "lineage.db"
    shutil.copy(sp_liq_db, copy)
    conn = sqlite3.connect(copy)
    conn.row_factory = sqlite3.Row
    target_component = conn.execute(
        """SELECT t.component_id,t.business_process_id,t.local_block_id,t.referenced_element_name,
                         t.referenced_project_name,bp.business_process_name
           FROM component t JOIN business_process bp ON bp.business_process_id=t.business_process_id
           WHERE bp.project_name='SP_LIQ' AND t.component_type='AptitudeServiceTarget'
             AND t.referenced_element_type='Target' AND t.referenced_element_name='AR_PAR_FEE_EVENTS'
             AND t.referenced_project_name='GP_SHARED'"""
    ).fetchone()
    assert target_component is not None
    caller_id = target_component["business_process_id"]
    shared_id = "BPR_TEST_GP_SHARED_FEE_EVENTS"
    shared_name = "AR_PAR_FEE_EVENTS Shared"
    call_component_id = "CMP_TEST_GP_SHARED_FEE_EVENTS_CALL"
    conn.execute(
        "INSERT INTO business_process (business_process_id,project_name,business_process_name) VALUES (?,?,?)",
        (shared_id, "GP_SHARED", shared_name),
    )
    conn.execute(
        """UPDATE business_lineage_step
           SET business_process_id=?,business_process_name=?
           WHERE business_process_id=? AND root_target_object_name=?""",
        (shared_id, shared_name, caller_id, target_component["referenced_element_name"]),
    )
    conn.execute(
        "UPDATE component SET business_process_id=? WHERE component_id=?",
        (shared_id, target_component["component_id"]),
    )
    conn.execute(
        """INSERT INTO component (
               component_id,business_process_id,local_block_id,component_type,component_name,
               is_active,is_visible,referenced_element_type,referenced_element_name,referenced_project_name
           ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            call_component_id,
            caller_id,
            "LOCAL_TEST_GP_SHARED_FEE_EVENTS_CALL",
            "AptitudeServiceBlock",
            "Call shared fee events",
            1,
            1,
            "BusinessProcess",
            shared_name,
            "GP_SHARED",
        ),
    )
    conn.execute(
        """INSERT INTO business_process_invocation (
               invocation_id,calling_business_process_id,call_component_id,
               referenced_business_process_name,referenced_project_name,
               referenced_business_process_id,resolution_status
           ) VALUES (?,?,?,?,?,?,?)""",
        (
            "INV_TEST_GP_SHARED_FEE_EVENTS",
            caller_id,
            call_component_id,
            shared_name,
            "GP_SHARED",
            shared_id,
            "RESOLVED",
        ),
    )
    conn.commit()
    conn.close()

    client = TestClient(create_app(str(copy)))
    response = client.get("/targets", params={"project": "SP_LIQ"})
    assert response.status_code == 200
    target = next(
        item for item in response.json()
        if item["object_name"] == "AR_PAR_FEE_EVENTS" and item["source_project"] == "GP_SHARED"
    )
    assert {p["business_process_name"] for p in target["business_processes"]} == {
        "AR_LIQ_EVENT_PROCESSING",
        shared_name,
    }
    summary = client.get(f"/targets/{target['object_id']}/summary", params={"project": "SP_LIQ"})
    assert summary.status_code == 200
    assert summary.json()["totals"]["with_lineage"] > 0
    column = next(c for c in summary.json()["columns"] if c["has_lineage"])
    params = {
        "project": "SP_LIQ",
        "object_id": target["object_id"],
        "column_id": column["column_id"],
    }
    graph = client.get("/lineage/graph", params=params)
    assert graph.status_code == 200
    assert graph.json()["has_lineage"] is True
    assert graph.json()["edges"]
    upstream = client.get("/lineage/upstream", params=params)
    assert upstream.status_code == 200
    assert upstream.json()["choices"]
    sources = client.get("/lineage/ultimate-sources", params=params)
    assert sources.status_code == 200
    assert sources.json()["terminal_sources"]


def test_gfrs_target_includes_lineage_from_its_block_callers(sp_liq_db):
    conn = sqlite3.connect(f"file:{sp_liq_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    target = next(t for t in target_definitions(conn, "SP_LIQ") if t["object_name"] == "PAR_GFRS_LIQ_TRADES")
    assert len(target["business_processes"]) == 13
    summary = summarize_target(conn, "SP_LIQ", target["object_id"])
    assert summary["totals"] == {"columns": 226, "with_lineage": 226}
    adjusted_amount = next(c for c in summary["columns"] if c["column_name"] == "ACC_AMT_ADJ")
    assert adjusted_amount["has_lineage"] is True
    assert adjusted_amount["source_count"] == 7
    assert adjusted_amount["hops_min"] == adjusted_amount["hops_max"] == 1
    conn.close()


def test_only_declared_columns_of_a_root_object_are_listed(sp_liq_db, tmp_path):
    import shutil

    copy = tmp_path / "lineage.db"
    shutil.copy(sp_liq_db, copy)
    conn = sqlite3.connect(copy)
    conn.row_factory = sqlite3.Row
    target = next(t for t in target_definitions(conn, "SP_LIQ") if t["object_name"] == "PAR_GFRS_LIQ_TRADES")
    all_names = [c["column_name"] for c in list_target_columns(conn, "SP_LIQ", target["object_id"])]
    assert len(all_names) == 226 and target["column_count"] == 226

    interim = [n for n in all_names if n.startswith("e_")]
    conn.execute(
        "UPDATE canonical_column SET is_declared=1, is_inferred=0 WHERE object_id IN "
        "(SELECT object_id FROM canonical_object WHERE object_name='PAR_GFRS_LIQ_TRADES') "
        f"AND column_name NOT IN ({','.join('?' for _ in interim)})",
        interim,
    )
    conn.commit()

    target = next(t for t in target_definitions(conn, "SP_LIQ") if t["object_name"] == "PAR_GFRS_LIQ_TRADES")
    names = [c["column_name"] for c in list_target_columns(conn, "SP_LIQ", target["object_id"])]
    assert target["column_count"] == 226 - len(interim)
    assert names == [n for n in all_names if n not in interim]
    summary = summarize_target(conn, "SP_LIQ", target["object_id"])
    assert [c["column_name"] for c in summary["columns"]] == [n for n in all_names if n not in interim]

    other = next(t for t in target_definitions(conn, "SP_LIQ") if t["object_name"] == "CM_PAR_LOAN_TRADES")
    assert other["column_count"] == 42
