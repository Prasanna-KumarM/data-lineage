import shutil
import sqlite3
import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / "src" / "api"))

from lineage_api.catalog import list_target_columns, list_target_objects  # noqa: E402
from lineage_api.detail import (  # noqa: E402
    RelationNotFound,
    get_relation_detail,
    get_step_detail,
)
from lineage_api.fpl_source_mapping import source_column_mappings, source_file_feeds  # noqa: E402
from lineage_api.migrations import add_business_process_columns  # noqa: E402
from lineage_api.upstream import (  # noqa: E402
    StepNotFound,
    get_root_choices,
    get_upstream_choices,
)


@pytest.fixture()
def real(lineage_db_path, tmp_path):
    target = tmp_path / "lineage.db"
    shutil.copy(lineage_db_path, target)
    c = sqlite3.connect(target)
    c.row_factory = sqlite3.Row
    add_business_process_columns(c)
    yield c
    c.close()


@pytest.fixture()
def sp_clo(real, lineage_db_path):
    if lineage_db_path.parent.name != "SP_CLO":
        pytest.skip("SP_CLO-specific expectations")
    return real


def _steps_of_type(conn, relation_type):
    return [r[0] for r in conn.execute(
        "SELECT step_id FROM business_lineage_step WHERE relation_type = ? ORDER BY step_id",
        (relation_type,),
    )]


def test_normalized_fpl_mappings_join_existing_source_columns_by_ids():
    with sqlite3.connect(":memory:") as conn:
        conn.executescript("""
            CREATE TABLE fpl_view_column_mapping (
                mapping_id TEXT, fpl_loader_mapping_id INTEGER, fpl_source_mapping_id INTEGER,
                view_name TEXT, output_ordinal INTEGER, view_output_column TEXT, par_column_id TEXT,
                par_column_name TEXT, fpl_source_column TEXT, expression TEXT, mapping_kind TEXT, mapping_status TEXT
            );
            CREATE TABLE fpl_loader_mapping (
                fpl_loader_mapping_id INTEGER, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
                portal_delivery_set TEXT, portal_view_name TEXT, match_status TEXT
            );
            CREATE TABLE fpl_source_file_mapping (
                fpl_source_mapping_id INTEGER, fpl_loader_mapping_id INTEGER, branch_index INTEGER,
                fpl_source_reference TEXT, fpl_table_name TEXT, fpl_table_version TEXT,
                workbook_delivery_set_in TEXT, source_file_name TEXT, match_status TEXT
            );
        """)
        sources = [
            (21, 9, "TIP_AMS_FIN_FUNDING", "5", "TIP_AMS_EOD", "AM_GPC_FU_.*\\.txt"),
            (22, 10, "TIP_SING_FIN_FUNDING", "5", "TIP_SNG_EOD", "SG_GPC_FU_.*\\.txt"),
            (23, 11, "TIP_NYC_FIN_FUNDING", "5", "TIP_NYC_EOD", "NY_GPC_FU_.*\\.txt"),
            (24, 12, "TIP_CEE_FIN_FUNDING", "3", "TIP_CEE_EOD", "CEE_GPC_FU_.*\\.txt"),
            (25, 13, "TIP_AMS_MASTER", "14", "TIP_AMS_EOD", "AM_GPC_MA_.*\\.txt"),
            (26, 14, "TIP_SING_MASTER", "13", "TIP_SNG_EOD", "SG_GPC_MA_.*\\.txt"),
            (27, 15, "TIP_NYC_MASTER", "13", "TIP_NYC_EOD", "NY_GPC_MA_.*\\.txt"),
            (28, 16, "TIP_CEE_MASTER", "5", "TIP_CEE_EOD", "CEE_GPC_MA_.*\\.txt"),
        ]
        conn.executemany("INSERT INTO fpl_loader_mapping VALUES (?,?,?,?,?,?,?)", [
            (loader_id, "TIP", "CM_TIP_FINANCING" if source_id <= 24 else "CM_TIP_MASTER",
             (loader_id - 9) % 4 + 1, delivery, "VIEW", "EXACT")
            for source_id, loader_id, table, version, delivery, filename in sources
        ])
        conn.executemany("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?,?,?,?,?,?)", [
            (source_id, loader_id, 1, f"owner.{table}_{version}@db", table, version, delivery, filename, "EXACT")
            for source_id, loader_id, table, version, delivery, filename in sources
        ])
        financing = "COL_e52ec22d048178ac4ca6f9b31080656d0b9c81df8ca5a27014dc09b6f73f891c"
        master = "COL_e5aee4ccf4acaf815619336cec3fc648d200fb78ecd4ede5c98e869e3b0da4cc"
        conn.executemany("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
            (f"mapping-{source_id}", loader_id, source_id, "PAR_OWNER.VIEW", 4, column,
             financing if source_id <= 24 else master, column, column.lower(), column.lower(), "DIRECT", "MATCHED")
            for source_id, loader_id, *_ in sources
            for column in ["MASTER_REFERENCE_ID" if source_id <= 24 else "BOOK_CODE"]
        ])
        for column_id, expected in [(financing, sources[:4]), (master, sources[4:])]:
            actual = source_column_mappings(conn, column_id)
            assert len(actual) == 4
            assert {(row["fpl_table_name"], row["fpl_table_version"], row["source_file_name"]) for row in actual} == {
                (table, version, filename) for _, _, table, version, _, filename in expected
            }
            assert {row["feed_match_status"] for row in actual} == {"EXACT"}


def test_normalized_branches_keep_source_identity_and_unresolved_rows():
    from lineage_api.export import _fpl_pairs, _fpl_summary

    with sqlite3.connect(":memory:") as conn:
        conn.executescript("""
            CREATE TABLE fpl_loader_mapping (
                fpl_loader_mapping_id INTEGER, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
                portal_delivery_set TEXT, portal_view_name TEXT, match_status TEXT
            );
            CREATE TABLE fpl_source_file_mapping (
                fpl_source_mapping_id INTEGER, fpl_loader_mapping_id INTEGER, branch_index INTEGER,
                fpl_source_reference TEXT, fpl_table_name TEXT, fpl_table_version TEXT,
                source_file_name TEXT, match_status TEXT
            );
            CREATE TABLE fpl_view_column_mapping (
                mapping_id TEXT, fpl_loader_mapping_id INTEGER, fpl_source_mapping_id INTEGER,
                par_column_id TEXT, fpl_source_column TEXT, expression TEXT, mapping_kind TEXT,
                mapping_status TEXT, output_ordinal INTEGER
            );
        """)
        conn.executemany("INSERT INTO fpl_loader_mapping VALUES (?,?,?,?,?,?,?)", [
            (1, "TIP", "SRC", 1, "TIP_AMS_EOD", "VIEW", "MULTI_SOURCE"),
            (2, "TIP", "OTHER", 1, "OTHER_EOD", "VIEW", "EXACT"),
        ])
        conn.executemany("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?,?,?,?,?)", [
            (branch, 1, branch, f"owner.table_{branch}@db", f"TABLE_{branch}", str(branch),
             f"file_{branch}.txt" if branch != 4 else None,
             "TRUNCATED" if branch == 3 else "UNMATCHED" if branch == 4 else "EXACT")
            for branch in range(1, 5)
        ])
        conn.executemany("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?)", [
            (f"mapping-{branch}", 1, branch, "col", f"source_{branch}", None, "DIRECT", "MATCHED", 4)
            for branch in range(1, 5)
        ] + [
            ("unresolved", 1, None, "col", None, None, None, "UNRESOLVED", None),
            ("wrong-loader", 2, 1, "col", "wrong", None, "DIRECT", "MATCHED", 4),
        ])
        feeds = source_file_feeds(conn, "SRC")
        mappings = source_column_mappings(conn, "col")
        assert len(feeds) == 4
        assert [feed["match_status"] for feed in feeds] == ["EXACT", "EXACT", "TRUNCATED", "UNMATCHED"]
        assert len(_fpl_pairs(feeds, mappings)) == 6
        assert next(row for row in mappings if row["mapping_id"] == "wrong-loader")["source_file_name"] is None
        assert next(row for row in mappings if row["mapping_id"] == "unresolved")["feed_match_status"] is None
        lines = _fpl_summary(feeds, mappings).splitlines()
        assert "TABLE_3_3.source_3 ( file_3.txt )" in lines
        assert "TABLE_4_4.source_4 ( Not available )" in lines
        assert not any("wrong" in line and "file_1.txt" in line for line in lines)


def test_fpl_column_mappings_use_exact_id_and_complete_feed_key(tmp_path):
    with sqlite3.connect(":memory:") as conn:
        assert source_column_mappings(conn, "col") == []
        conn.executescript("""
            CREATE TABLE fpl_view_column_mapping (
                mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
                portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
                expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
            );
            CREATE TABLE fpl_source_file_mapping (
                par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER, portal_delivery_set TEXT
            );
        """)
        conn.executemany("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?)", [
            ("TIP", "TABLE_A", 1, "CORRECT"), ("OTHER", "TABLE_A", 1, "WRONG_SOURCE"),
            ("TIP", "TABLE_B", 1, "WRONG_TABLE"),
        ])
        conn.executemany("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            ("one", "TIP", "TABLE_A", 1, "VIEW", "col", "FPL_A", "source_a", "source_a", "DIRECT", "MATCHED", 1, 1),
            ("two", "TIP", "TABLE_A", 1, "VIEW", "col", "FPL_B", "source_b", "UPPER(source_b)", "EXPRESSION", "MATCHED", 2, 1),
            ("three", "TIP", "TABLE_A", 1, "VIEW", "col", None, None, None, None, "UNRESOLVED", None, None),
            ("other", "TIP", "TABLE_A", 1, "VIEW", "other_col", "FPL_C", "wrong", "wrong", "DIRECT", "MATCHED", 1, 1),
        ])
        rows = source_column_mappings(conn, "col")
        assert len(rows) == 3
        assert {row["delivery_set"] for row in rows} == {"CORRECT"}
        assert {row["mapping_status"] for row in rows} == {"MATCHED", "UNRESOLVED"}
        assert next(row for row in rows if row["mapping_id"] == "two")["expression"] == "UPPER(source_b)"
        assert source_column_mappings(conn, "missing") == []


def test_fpl_feed_interface_id_is_used_only_when_field_exists():
    with sqlite3.connect(":memory:") as conn:
        conn.execute("""CREATE TABLE fpl_source_file_mapping (
            par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER, portal_delivery_set TEXT,
            portal_view_name TEXT, fpl_table_name TEXT, fpl_table_version TEXT, source_file_name TEXT,
            match_status TEXT)""")
        conn.execute("INSERT INTO fpl_source_file_mapping VALUES ('TIP','SRC',1,'DELIVERY','VIEW','FPL','5','file.*','EXACT')")
        row = source_file_feeds(conn, "SRC")[0]
        assert row["fpl_interface_id"] is None
        assert (row["par_source"], row["par_table_name"], row["par_processing_unit"]) == ("TIP", "SRC", 1)
        conn.execute("ALTER TABLE fpl_source_file_mapping ADD COLUMN fpl_interface_id TEXT")
        conn.execute("UPDATE fpl_source_file_mapping SET fpl_interface_id='IFACE-1'")
        assert source_file_feeds(conn, "SRC")[0]["fpl_interface_id"] == "IFACE-1"


def test_fpl_column_mappings_preserve_each_branch_table_and_version():
    with sqlite3.connect(":memory:") as conn:
        conn.execute("""CREATE TABLE fpl_view_column_mapping (
            mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
            portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
            expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
        )""")
        conn.execute("""CREATE TABLE fpl_source_file_mapping (
            par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER, portal_delivery_set TEXT,
            fpl_table_name TEXT, fpl_table_version TEXT, source_file_name TEXT
        )""")
        conn.executemany("INSERT INTO fpl_source_file_mapping VALUES (?,?,?,?,?,?,?)", [
            ("TIP", "AR_TIP_ACCOUNTING_EVENTS", 1, "TIP_AMS_EOD", None, None, None),
            ("TIP", "OTHER", 1, "TIP_AMS_EOD", "TIP_AMS_ACCOUNT_EVENTS", "4", "correct.txt"),
            ("TIP", "OTHER", 2, "TIP_AMS_EOD", "TIP_AMS_ACCOUNT_EVENTS", "4", "correct.txt"),
            ("TIP", "OTHER", 3, "TIP_AMS_EOD", "TIP_AMS_ACCR_AMORT_EVT", "1", "first.txt"),
            ("TIP", "OTHER", 4, "TIP_AMS_EOD", "TIP_AMS_ACCR_AMORT_EVT", "1", "second.txt"),
            ("TIP", "OTHER", 5, "TIP_AMS_EOD", "TIP_AMS_CHARGE_ACCR_AMORT_EV", "2", "wrong-version.txt"),
        ])
        conn.executemany("INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (f"mapping-{branch}", "TIP", "AR_TIP_ACCOUNTING_EVENTS", 1, "VIEW", "col", table,
             "master_reference_id", "master_reference_id", "DIRECT", "MATCHED", branch, 4)
            for branch, table in enumerate([
                "fpl_par_user.tip_ams_account_events_4@fpl_par",
                "fpl_par_user.tip_ams_accr_amort_evt_1@fpl_par",
                "fpl_par_user.tip_ams_charge_accr_amort_ev_1@fpl_par",
                "fpl_par_user.tip_ams_charges_events_2@fpl_par",
            ], start=1)
        ])
        mappings = source_column_mappings(conn, "col")
        assert [(row["fpl_table_name"], row["fpl_table_version"]) for row in mappings] == [
            ("TIP_AMS_ACCOUNT_EVENTS", "4"), ("TIP_AMS_ACCR_AMORT_EVT", "1"),
            ("TIP_AMS_CHARGE_ACCR_AMORT_EV", "1"), ("TIP_AMS_CHARGES_EVENTS", "2"),
        ]
        assert [row["source_file_name"] for row in mappings] == [None, None, None, None]


def test_fpl_column_mappings_are_exposed_on_owning_step(tmp_path):
    from fastapi.testclient import TestClient
    from lineage_api.app import create_app

    original = ROOT / "outputs" / "SP_CLO" / "lineage.db"
    if not original.is_file():
        pytest.skip("SP_CLO lineage DB is not available")
    database = tmp_path / "lineage.db"
    shutil.copy(original, database)
    with sqlite3.connect(database) as conn:
        step_id, source_id = conn.execute(
            "SELECT step_id,source_column_id FROM business_lineage_step WHERE source_column_id IS NOT NULL LIMIT 1"
        ).fetchone()
        conn.executescript("""
            CREATE TABLE fpl_view_column_mapping (
                mapping_id TEXT, par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER,
                portal_view_name TEXT, par_column_id TEXT, fpl_source_table TEXT, fpl_source_column TEXT,
                expression TEXT, mapping_kind TEXT, mapping_status TEXT, branch_index INTEGER, output_ordinal INTEGER
            );
            CREATE TABLE fpl_source_file_mapping (
                par_source TEXT, par_table_name TEXT, par_processing_unit INTEGER, portal_delivery_set TEXT
            );
        """)
        conn.execute("INSERT INTO fpl_source_file_mapping VALUES ('TIP','TABLE_A',1,'TIP_AMS_EOD')")
        conn.execute(
            "INSERT INTO fpl_view_column_mapping VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("mapping", "TIP", "TABLE_A", 1, "VIEW", source_id, "schema.fpl_table_5@db", "fpl_column", "UPPER(fpl_column)", "EXPRESSION", "MATCHED", 1, 2),
        )
    response = TestClient(create_app(str(database))).get(f"/steps/{step_id}")
    assert response.status_code == 200
    assert response.json()["fpl_source_column_mappings"] == [{
        "mapping_id": "mapping", "par_processing_unit": 1, "delivery_set": "TIP_AMS_EOD",
        "portal_view_name": "VIEW", "fpl_source_table": "schema.fpl_table_5@db", "fpl_source_column": "fpl_column",
        "fpl_table_name": "FPL_TABLE", "fpl_table_version": "5", "source_file_name": None,
        "feed_match_status": None, "fpl_loader_mapping_id": None, "fpl_source_mapping_id": None,
        "expression": "UPPER(fpl_column)", "mapping_kind": "EXPRESSION", "mapping_status": "MATCHED",
        "branch_index": 1, "output_ordinal": 2,
        "par_source": "TIP", "par_table_name": "TABLE_A",
    }]


def _target(conn, object_name, column_name):
    obj = next(
        o for o in list_target_objects(conn, "SP_CLO")
        if o["object_name"] == object_name and o["source_project"] == "SP_CLO"
    )
    col = next(
        c for c in list_target_columns(conn, "SP_CLO", obj["object_id"])
        if c["column_name"] == column_name
    )
    return obj["object_id"], col["column_id"]


# --- real DB: every step agrees with the materialised step row ---------------------------------

def test_step_detail_matches_step_row_for_every_step(real):
    for s in real.execute("SELECT * FROM business_lineage_step").fetchall():
        d = get_step_detail(real, s["step_id"])
        assert d["relation_id"] == s["relation_id"]
        assert d["relation_type"] == s["relation_type"]
        assert (d["source"]["object_id"], d["source"]["column_id"]) == (s["source_object_id"], s["source_column_id"])
        assert (d["target"]["object_id"], d["target"]["column_id"]) == (s["target_object_id"], s["target_column_id"])
        assert (d["source"]["object_name"], d["source"]["column_name"]) == (s["source_object_name"], s["source_column_name"])
        assert (d["target"]["object_name"], d["target"]["column_name"]) == (s["target_object_name"], s["target_column_name"])
        assert d["component"]["component_id"] == s["component_id"]
        assert d["component"]["component_name"] == s["component_name"]
        assert d["component"]["component_type"] == s["component_type"]
        assert d["confidence"]["confidence_class"] == s["confidence_class"]
        assert d["confidence"]["reason_code"] == s["confidence_reason_code"]
        assert d["traversal_path"] == s["traversal_path"]
        assert d["driving_expression"] == s["driving_expression"]
        assert d["result_expression"] == s["result_expression"]
        assert d["expression_id"] == s["expression_id"]
        assert d["business_process"] == {
            "business_process_id": s["business_process_id"],
            "business_process_name": s["business_process_name"],
        }
        assert (d["step_id"], d["path_id"], d["lineage_level"]) == (s["step_id"], s["path_id"], s["lineage_level"])


def test_dependencies_match_table_for_every_relation(real):
    for (rid,) in real.execute("SELECT DISTINCT relation_id FROM business_lineage_step").fetchall():
        expected = real.execute(
            "SELECT COUNT(*) FROM expression_dependency WHERE relation_id = ?", (rid,)
        ).fetchone()[0]
        deps = get_relation_detail(real, rid)["dependencies"]
        assert len(deps) == expected
        assert [d["operand_order"] for d in deps] == sorted(d["operand_order"] for d in deps)


def test_relation_lists_every_step_that_uses_it(real):
    shared = real.execute(
        "SELECT relation_id FROM business_lineage_step GROUP BY relation_id HAVING COUNT(*) > 1"
    ).fetchall()
    assert shared
    for (rid,) in shared:
        expected = [r[0] for r in real.execute(
            "SELECT step_id FROM business_lineage_step WHERE relation_id = ? ORDER BY step_id", (rid,))]
        assert get_relation_detail(real, rid)["step_ids"] == expected
        assert len(expected) > 1


def test_detail_is_json_serialisable(real):
    import json
    for (sid,) in real.execute("SELECT step_id FROM business_lineage_step").fetchall():
        json.dumps(get_step_detail(real, sid))


def test_unknown_ids_raise(real):
    with pytest.raises(StepNotFound):
        get_step_detail(real, "BLS_nope")
    with pytest.raises(RelationNotFound):
        get_relation_detail(real, "MAP_nope")


# --- real DB: relation kinds -------------------------------------------------------------------------

def test_not_persisted_exposes_stored_reason_only(real):
    steps = _steps_of_type(real, "NOT_PERSISTED")
    assert len(steps) == 6
    for sid in steps:
        d = get_step_detail(real, sid)
        assert d["persistence"] == {
            "status": "NOT_PERSISTED",
            "reason_code": "TARGET_ATTRIBUTE_ABSENT_FROM_EDF_MAPPING",
            "reason": None,
        }
        assert d["source"]["object_name"] == "NOT_PERSISTED"
        assert d["confidence"]["confidence_class"] == "Inferred"


def test_persisted_relations_have_no_persistence_block(real):
    for rt in ("EXPLICIT_INATTR", "AUTO_MAP_BY_NAME", "EXPRESSION"):
        assert get_step_detail(real, _steps_of_type(real, rt)[0])["persistence"] is None


def test_expression_steps_separate_condition_from_value(real):
    for sid in _steps_of_type(real, "EXPRESSION"):
        d = get_step_detail(real, sid)
        assert d["expression_id"]
        assert d["driving_expression"] and d["result_expression"]
        assert d["driving_expression"] != d["result_expression"]
        assert len(d["dependencies"]) >= 1


def test_constant_and_function_relations_have_no_expression_block(real):
    for rt in ("CONSTANT_ASSIGNMENT", "RUNTIME_FUNCTION_ASSIGNMENT"):
        for sid in _steps_of_type(real, rt):
            d = get_step_detail(real, sid)
            assert d["expression_id"] is None
            assert d["driving_expression"] is None and d["result_expression"] is None
            assert d["relation_type"] == rt


def test_enrichment_steps_carry_traversal_and_component(real):
    for sid in _steps_of_type(real, "ENRICHMENT_LOOKUP"):
        d = get_step_detail(real, sid)
        assert d["component"]["component_name"]
        assert d["relation_type"] == "ENRICHMENT_LOOKUP"


# --- real DB: SP_CLO concrete case ---------------------------------------------------------------------------

def test_sp_clo_mde_code_case_branches(sp_clo):
    obj, col = _target(sp_clo, "AR_PAR_LOAN_EVENTS", "MDE_CODE")
    (root,) = get_root_choices(sp_clo, "SP_CLO", obj, col)
    top = get_step_detail(sp_clo, root["step_id"])
    assert top["relation_type"] == "EXPLICIT_PATHFROM_PATHTO"
    assert top["business_process"]["business_process_name"] == "AR_CLO_EVENT_PROCESSING"
    assert top["source"]["column_name"] == "e_product_group"
    assert top["target"]["column_name"] == "MDE_CODE"
    assert top["persistence"] is None and top["dependencies"] == []

    branches = {
        b["driving_expression"]: get_step_detail(sp_clo, b["step_id"])
        for b in get_upstream_choices(sp_clo, root["step_id"])
    }
    assert set(branches) == {'AEF_EVENT_CODE=="E011"', "ELSE"}
    assert all(b["result_expression"] == '"CLO"' for b in branches.values())
    assert len({b["relation_id"] for b in branches.values()}) == 2
    assert len({b["expression_id"] for b in branches.values()}) == 2
