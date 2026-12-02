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
    rows = conn.execute(
        f"""SELECT par_processing_unit, portal_delivery_set, portal_view_name,
                   fpl_table_name, fpl_table_version, source_file_name, match_status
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
        }
        for row in rows
    ]
