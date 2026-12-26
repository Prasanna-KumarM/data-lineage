"""Whole lineage graph of one target column: endpoints as nodes, mappings as edges (graph view).

Edges point from the target side to the source side. A shared upstream endpoint is one node with
several incoming edges, so the size follows the distinct mappings rather than the number of routes.
"""
import sqlite3
from typing import Any

from lineage_api.graph import StepGraph, invocation_graph
from lineage_api.sources import _terminal_id
from lineage_api.summary import source_kind
from lineage_api.target_catalog import target_column_pairs

TARGET_ID = "target"

_STEPS_SQL = """
    SELECT s.step_id, s.business_process_id, s.business_process_name, s.lineage_level, s.is_terminal, s.relation_id, s.relation_type,
           s.source_object_id, s.source_column_id, s.source_object_name, s.source_column_name,
           s.target_object_id, s.target_column_id,
           s.root_target_object_name, s.root_target_column_name,
           s.driving_expression, s.result_expression, s.component_name, s.confidence_class, s.traversal_path,
           o.object_type
    FROM business_lineage_step s
    JOIN business_process bp ON bp.business_process_id = s.business_process_id
    LEFT JOIN canonical_object o ON o.object_id = s.source_object_id
    WHERE s.root_target_object_id = ? AND s.root_target_column_id = ?
"""


def build_column_graph(
    conn: sqlite3.Connection,
    project: str,
    object_id: str,
    column_id: str,
    business_process_id: str | None = None,
    *, step_graph=None,
) -> dict[str, Any]:
    sql = _STEPS_SQL
    if business_process_id is not None:
        sql += " AND s.business_process_id = ?"
        params: tuple = (object_id, column_id, business_process_id)
    else:
        sql += " AND bp.project_name = ?"
        params = (object_id, column_id, project)
    steps = conn.execute(sql, params).fetchall()
    graph = step_graph or StepGraph(steps)
    roots = set(graph.root_ids())
    distances = {root: (1, 1) for root in roots}
    for step_id in reversed(graph.bottom_up()):
        minimum, maximum = distances[step_id]
        for child in graph.kids_of(graph.by_id[step_id]):
            previous = distances.get(child, (minimum + 1, maximum + 1))
            distances[child] = (min(previous[0], minimum + 1), max(previous[1], maximum + 1))
    reachable = sorted(graph.reachable(), key=lambda i: (distances[i][0], i))

    def stage_context(children):
        return tuple(sorted({(graph.by_id[child]['business_process_id'] or '',
                              graph.by_id[child]['lineage_level']) for child in children}))

    contexts = {}
    for step_id in reachable:
        step = graph.by_id[step_id]
        children = graph.kids_of(step)
        if children:
            endpoint = f"E|{step['source_object_id']}|{step['source_column_id']}"
            contexts.setdefault(endpoint, set()).add(stage_context(children))
    source_nodes = {}
    parent_nodes = {}
    for step_id in reachable:
        step = graph.by_id[step_id]
        children = graph.kids_of(step)
        if children:
            endpoint = f"E|{step['source_object_id']}|{step['source_column_id']}"
            context = stage_context(children)
            stage = '|'.join(f'{process}:{level}' for process, level in context)
            node_id = endpoint if len(contexts[endpoint]) == 1 else f"{endpoint}|stage:{stage}"
            source_nodes[step_id] = node_id
            for child in children:
                parent_nodes[child] = node_id

    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple, dict[str, Any]] = {}
    leaf_relations: dict[str, set[str]] = {}

    if reachable:
        first = graph.by_id[reachable[0]]
        nodes[TARGET_ID] = {
            "node_id": TARGET_ID,
            "role": "target",
            "object_name": first["root_target_object_name"],
            "column_name": first["root_target_column_name"],
            "object_type": None,
            "kind": None,
            "column_id": column_id,
            "condition": None,
            "result_expression": None,
            "hops_min": 0,
            "hops_max": 0,
        }

    for step_id in reachable:
        s = graph.by_id[step_id]
        hop, maximum_hop = distances[step_id]
        if step_id in roots:
            from_id = TARGET_ID
        else:
            from_id = parent_nodes[step_id]
        is_leaf = not graph.kids_of(s)
        if is_leaf:
            to_id = f"T|{_terminal_id(s)}"
            leaf_relations.setdefault(to_id, set()).add(s["relation_type"])
        else:
            to_id = source_nodes[step_id]

        node = nodes.get(to_id)
        if node is None:
            nodes[to_id] = {
                "node_id": to_id,
                "role": "source" if is_leaf else "intermediate",
                "object_name": s["source_object_name"],
                "column_name": s["source_column_name"],
                "object_type": s["object_type"],
                "kind": None,
                "column_id": s["source_column_id"],
                "condition": s["driving_expression"] if is_leaf else None,
                "result_expression": s["result_expression"] if is_leaf else None,
                "hops_min": hop,
                "hops_max": maximum_hop,
                "_object_type": s["object_type"],
            }
        else:
            node["hops_min"] = min(node["hops_min"], hop)
            node["hops_max"] = max(node["hops_max"], maximum_hop)

        # Contributor mappings share one edge: endpoints, kind and expressions are identical.
        key = (from_id, to_id, s["relation_type"], s["driving_expression"], s["result_expression"])
        edge = edges.get(key)
        if edge is None:
            edges[key] = {
                "edge_id": f"{from_id}>{to_id}#{len(edges)}",
                "from_node": from_id,
                "to_node": to_id,
                "relation_id": s["relation_id"],
                "step_ids": [step_id],
                "relation_type": s["relation_type"],
                "component_name": s["component_name"],
                "business_process_name": s["business_process_name"],
                "confidence_class": s["confidence_class"],
                "traversal_path": s["traversal_path"],
                "condition": s["driving_expression"],
                "result_expression": s["result_expression"],
                "hop": hop,
            }
        else:
            edge["step_ids"].append(step_id)
            edge["hop"] = min(edge["hop"], hop)

    for node_id, node in nodes.items():
        if node["role"] == "source":
            node["kind"] = source_kind(node.pop("_object_type"), leaf_relations[node_id])
        else:
            node.pop("_object_type", None)

    ordered_nodes = sorted(
        nodes.values(), key=lambda n: (n["hops_min"], n["object_name"], n["column_name"], n["node_id"])
    )
    ordered_edges = sorted(edges.values(), key=lambda e: (e["hop"], e["from_node"], e["to_node"], e["edge_id"]))
    sources = [n for n in ordered_nodes if n["role"] == "source"]
    return {
        "project": project,
        "object_id": object_id,
        "column_id": column_id,
        "has_lineage": bool(reachable),
        "nodes": ordered_nodes,
        "edges": ordered_edges,
        "totals": {
            "nodes": len(ordered_nodes),
            "edges": len(ordered_edges),
            "sources": len(sources),
            "hops_max": max((n["hops_max"] for n in ordered_nodes), default=0),
        },
    }


def build_target_graph(
    conn: sqlite3.Connection, project: str, object_id: str, column_id: str
) -> dict[str, Any]:
    """Combine the target-backed physical roots while retaining their mapping edges."""
    pairs = target_column_pairs(conn, project, object_id, column_id)
    if not pairs:
        return {
            "project": project, "object_id": object_id, "column_id": column_id,
            "has_lineage": False, "nodes": [], "edges": [],
            "totals": {"nodes": 0, "edges": 0, "sources": 0, "hops_max": 0},
        }

    composed = invocation_graph(conn, pairs)
    if composed.composed:
        _, root_id, root_column_id = pairs[0]
        graph = build_column_graph(conn, project, root_id, root_column_id, step_graph=composed)
        graph.update(object_id=object_id, column_id=column_id)
        return graph

    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[str, dict[str, Any]] = {}
    for bp_id, root_id, root_column_id in pairs:
        graph = build_column_graph(conn, project, root_id, root_column_id, bp_id)
        for node in graph["nodes"]:
            current = nodes.get(node["node_id"])
            if current is None:
                nodes[node["node_id"]] = dict(node)
            else:
                current["hops_min"] = min(current["hops_min"], node["hops_min"])
                current["hops_max"] = max(current["hops_max"], node["hops_max"])
        prefix = f"{bp_id}:{root_id}:{root_column_id}:"
        for edge in graph["edges"]:
            merged = dict(edge)
            merged["edge_id"] = prefix + edge["edge_id"]
            edges[merged["edge_id"]] = merged

    ordered_nodes = sorted(
        nodes.values(), key=lambda n: (n["hops_min"], n["object_name"], n["column_name"], n["node_id"])
    )
    ordered_edges = sorted(edges.values(), key=lambda e: (e["hop"], e["from_node"], e["to_node"], e["edge_id"]))
    sources = [n for n in ordered_nodes if n["role"] == "source"]
    return {
        "project": project,
        "object_id": object_id,
        "column_id": column_id,
        "has_lineage": bool(ordered_edges),
        "nodes": ordered_nodes,
        "edges": ordered_edges,
        "totals": {
            "nodes": len(ordered_nodes),
            "edges": len(ordered_edges),
            "sources": len(sources),
            "hops_max": max((n["hops_max"] for n in ordered_nodes), default=0),
        },
    }
