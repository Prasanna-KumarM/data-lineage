"""Immediate-upstream navigation service (UI-04).

The children of a step are the steps of the same root target and Business Process, one level
deeper, whose target endpoint is this step's source endpoint. Steps are matched by endpoint,
not by path_id: two mappings that reach one endpoint share its upstream, and a branch the
user did not choose stays out because its endpoint differs.
"""
import sqlite3
from typing import Any


class StepNotFound(LookupError):
    pass


_CHOICE_SELECT = """
    SELECT c.step_id, c.relation_id, c.relation_type,
           c.source_object_id, c.source_column_id, c.source_object_name, c.source_column_name,
           c.target_object_id, c.target_column_id, c.target_object_name, c.target_column_name,
           c.component_id, c.component_name, c.component_type,
           c.business_process_id, c.business_process_name,
           c.confidence_class, c.confidence_reason_code,
           c.traversal_path, c.driving_expression, c.result_expression, c.expression_id,
           c.lineage_level, c.is_terminal,
           (SELECT COUNT(*) FROM business_lineage_step g
             WHERE g.root_target_object_id = c.root_target_object_id
               AND g.root_target_column_id = c.root_target_column_id
               AND g.business_process_id IS c.business_process_id
               AND g.lineage_level = c.lineage_level + 1
               AND g.target_object_id = c.source_object_id
               AND g.target_column_id = c.source_column_id
               AND c.is_terminal = 0) AS upstream_choice_count
"""

_ORDER = " ORDER BY c.source_object_name, c.source_column_name, c.step_id"


def _has_contributors(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='business_lineage_step_contributor'"
    ).fetchone() is not None


def _choice_select(conn: sqlite3.Connection) -> str:
    contributors = (
        "COALESCE((SELECT COUNT(*) FROM business_lineage_step_contributor bc WHERE bc.step_id = c.step_id), 1)"
        if _has_contributors(conn)
        else "1"
    )
    return _CHOICE_SELECT + f", {contributors} AS contributor_count "


def _to_choice(row: sqlite3.Row) -> dict[str, Any]:
    choice = dict(row)
    count = choice["upstream_choice_count"]
    # Extractor-populated is_terminal wins; otherwise a leaf is a step with no children.
    choice["is_terminal"] = bool(choice["is_terminal"]) or count == 0
    choice["has_more_upstream"] = not choice["is_terminal"]
    return choice


def _attach_components(conn: sqlite3.Connection, choices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Names of every component contributing to each choice, sorted; only for merged paths."""
    if not _has_contributors(conn):
        return choices
    ids = [c["step_id"] for c in choices if c["contributor_count"] > 1]
    if not ids:
        return choices
    marks = ",".join("?" for _ in ids)
    names: dict[str, list[str]] = {}
    for row in conn.execute(
        f"""SELECT bc.step_id, co.component_name
            FROM business_lineage_step_contributor bc
            JOIN column_relation r ON r.relation_id = bc.relation_id
            LEFT JOIN component co ON co.component_id = r.component_id
            WHERE bc.step_id IN ({marks})
            ORDER BY co.component_name""",
        ids,
    ):
        bucket = names.setdefault(row["step_id"], [])
        name = row["component_name"] or "No component"
        if name not in bucket:
            bucket.append(name)
    for choice in choices:
        if choice["step_id"] in names:
            choice["contributor_components"] = names[choice["step_id"]]
    return choices


def get_root_choices(
    conn: sqlite3.Connection,
    project: str,
    object_id: str,
    column_id: str,
    business_process_id: str | None = None,
) -> list[dict[str, Any]]:
    """Immediate upstream choices of the selected target column (level-0 steps)."""
    process_filter = ""
    params: tuple = (object_id, column_id)
    if business_process_id is not None:
        process_filter = " AND c.business_process_id = ?"
        params += (business_process_id,)
    else:
        process_filter = " AND bp.project_name = ?"
        params += (project,)
    rows = conn.execute(
        _choice_select(conn)
        + """FROM business_lineage_step c
             JOIN business_process bp ON bp.business_process_id = c.business_process_id
             WHERE c.lineage_level = 0
               AND c.root_target_object_id = ? AND c.root_target_column_id = ?"""
        + process_filter
        + _ORDER,
        params,
    ).fetchall()
    return _attach_components(conn, [_to_choice(r) for r in rows])


def get_upstream_choices(conn: sqlite3.Connection, step_id: str) -> list[dict[str, Any]]:
    """Immediate upstream choices of the source endpoint of the given step."""
    from lineage_api.graph import invocation_graph_for_step

    graph = invocation_graph_for_step(conn, step_id)
    if graph.composed:
        return choices_from_graph(conn, graph, graph.kids_of(graph.by_id[step_id]))
    if conn.execute(
        "SELECT 1 FROM business_lineage_step WHERE step_id = ?", (step_id,)
    ).fetchone() is None:
        raise StepNotFound(step_id)
    rows = conn.execute(
        _choice_select(conn)
        + """FROM business_lineage_step p
             JOIN business_lineage_step c
               ON c.root_target_object_id = p.root_target_object_id
              AND c.root_target_column_id = p.root_target_column_id
              AND c.business_process_id IS p.business_process_id
              AND c.lineage_level = p.lineage_level + 1
              AND c.target_object_id = p.source_object_id
              AND c.target_column_id = p.source_column_id
             WHERE p.step_id = ? AND p.is_terminal = 0"""
        + _ORDER,
        (step_id,),
    ).fetchall()
    return _attach_components(conn, [_to_choice(r) for r in rows])


def choices_from_graph(conn, graph, step_ids):
    if not step_ids:
        return []
    marks = ','.join('?' for _ in step_ids)
    rows = conn.execute(_choice_select(conn) +
                        f'FROM business_lineage_step c WHERE c.step_id IN ({marks})' + _ORDER,
                        step_ids).fetchall()
    choices = []
    for row in rows:
        choice = dict(row)
        choice['upstream_choice_count'] = len(graph.kids_of(graph.by_id[row['step_id']]))
        choice['is_terminal'] = choice['upstream_choice_count'] == 0
        choices.append(_to_choice(choice))
    return _attach_components(conn, choices)
