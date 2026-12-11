"""Read optional FPL source-file mappings from the FPL lineage database."""
from __future__ import annotations

import sqlite3
from typing import Any

_TABLE = "fpl_source_file_mapping"
_REQUIRED_COLUMNS = {
    "par_source",
    "par_table_name",
    "par_processing_unit",
    "portal_delivery_set",
    "portal_view_name",
    "fpl_table_name",
    "fpl_table_version",
    "source_file_name",
    "match_status",
}


def source_file_feeds(conn: sqlite3.Connection, table_name: str) -> list[dict[str, Any]]:
    """Return feed rows matching a source table name, or [] if the optional table is absent."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (_TABLE,)
    ).fetchone()
    if exists is None:
        return []
    columns = {row[1] for row in conn.execute(f"PRAGMA table_info({_TABLE})")}
    if not _REQUIRED_COLUMNS <= columns:
        return []
    interface_id = "fpl_interface_id" if "fpl_interface_id" in columns else "NULL"
    rows = conn.execute(
        f"""SELECT par_processing_unit, portal_delivery_set, portal_view_name,
                   fpl_table_name, fpl_table_version, source_file_name, match_status,
                   par_source, par_table_name, {interface_id} AS fpl_interface_id
            FROM {_TABLE}
            WHERE upper(par_table_name)=?
            ORDER BY par_processing_unit, portal_delivery_set, fpl_table_name""",
        (table_name.upper(),),
    ).fetchall()
    return [
        {
            "par_processing_unit": row[0],
            "delivery_set": row[1],
            "portal_view_name": row[2],
            "fpl_table_name": row[3],
            "fpl_table_version": row[4],
            "source_file_name": row[5],
            "match_status": row[6],
            "par_source": row[7],
            "par_table_name": row[8],
            "fpl_interface_id": row[9],
        }
        for row in rows
    ]


def source_column_mappings(conn: sqlite3.Connection, column_id: str | None) -> list[dict[str, Any]]:
    """Return the FPL mappings of one canonical source column and their matching delivery sets."""
    if not column_id or conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fpl_view_column_mapping'"
    ).fetchone() is None:
        return []
    has_feeds = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='fpl_source_file_mapping'"
    ).fetchone() is not None
    feed_join = """LEFT JOIN fpl_source_file_mapping f
        ON f.par_source=m.par_source AND f.par_table_name=m.par_table_name
        AND f.par_processing_unit=m.par_processing_unit""" if has_feeds else ""
    delivery_set = "f.portal_delivery_set" if has_feeds else "NULL"
    rows = conn.execute(
        f"""SELECT m.mapping_id,m.par_processing_unit,{delivery_set} AS delivery_set,
                   m.portal_view_name,m.fpl_source_table,m.fpl_source_column,m.expression,
                   m.mapping_kind,m.mapping_status,m.branch_index,m.output_ordinal,
                   m.par_source,m.par_table_name
            FROM fpl_view_column_mapping m {feed_join}
            WHERE m.par_column_id=?
            ORDER BY m.par_processing_unit,m.branch_index,m.output_ordinal,m.mapping_id""",
        (column_id,),
    ).fetchall()
    fields = (
        "mapping_id", "par_processing_unit", "delivery_set", "portal_view_name",
        "fpl_source_table", "fpl_source_column", "expression", "mapping_kind",
        "mapping_status", "branch_index", "output_ordinal",
        "par_source", "par_table_name",
    )
    return [dict(zip(fields, row)) for row in rows]
