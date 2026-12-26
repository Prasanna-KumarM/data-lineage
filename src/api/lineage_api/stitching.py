"""Read-only, one-boundary composition of explicitly configured project lineage."""
from collections import defaultdict, deque
from copy import deepcopy
from itertools import islice
import sqlite3
import hashlib
import json
from typing import Any

from lineage_api.db import DatabaseUnavailable, SchemaMismatch, check_schema, open_readonly
from lineage_api.lineage_graph import build_target_graph
from lineage_api.summary import PATH_PREVIEW_LIMIT, path_source_key
from lineage_api.target_catalog import list_target_columns, target_definitions


def graph_order(graph: dict) -> list[str]:
    nodes = {node["node_id"] for node in graph["nodes"]}
    incoming = dict.fromkeys(nodes, 0)
    children = defaultdict(list)
    for edge in graph["edges"]:
        incoming[edge["to_node"]] += 1
        children[edge["from_node"]].append(edge["to_node"])
    queue = deque(sorted(node for node, count in incoming.items() if not count))
    ordered = []
    while queue:
        node = queue.popleft()
        ordered.append(node)
        for child in children[node]:
            incoming[child] -= 1
            if not incoming[child]:
                queue.append(child)
    if len(ordered) != len(nodes):
        raise ValueError("The lineage graph contains a cycle.")
    return ordered


def _namespace(graph: dict, project: str, root_id: str = "target") -> tuple[list[dict], list[dict]]:
    contexts = {}
    if root_id != "target":
        outgoing = defaultdict(list)
        for edge in graph["edges"]:
            outgoing[edge["from_node"]].append(edge)
        try:
            ordered = graph_order(graph)
        except ValueError:
            ordered = []
        for node_id in reversed(ordered):
            branches = sorted((edge.get("relation_id") or "", edge.get("relation_type") or "",
                               edge.get("condition") or "", edge.get("result_expression") or "",
                               contexts[edge["to_node"]]) for edge in outgoing[node_id])
            contexts[node_id] = hashlib.sha256(json.dumps([node_id, branches]).encode()).hexdigest()
    identities = {
        node["node_id"]: (
            root_id if node["role"] == "target" else
            f"{project}|{contexts.get(node['node_id'], root_id)}|{node['node_id']}"
            if root_id != "target" and node["role"] == "intermediate" else
            f"{project}|{node['node_id']}"
        )
        for node in graph["nodes"]
    }
    nodes = [dict(node, node_id=identities[node["node_id"]], project=project) for node in graph["nodes"]]
    edges = [
        dict(edge, edge_id=f"{project}|{root_id}|{edge['edge_id']}",
             from_node=identities[edge["from_node"]], to_node=identities[edge["to_node"]], project=project)
        for edge in graph["edges"]
    ]
    return nodes, edges


def stitch_graph(graph: dict, registry: Any, configuration: dict, catalog_cache=None) -> dict:
    project = graph["project"]
    result = deepcopy(graph)
    nodes, edges = _namespace(result, project)
    result.update(nodes=nodes, edges=edges, stitching_enabled=True, stitched_projects=[project], warnings=[])
    upstream = configuration.get("upstream_project")
    bridges = set(configuration.get("bridge_tables") or [])
    if not upstream or not bridges or upstream == project:
        result["warnings"].append("Stitching requires a different upstream project and at least one bridge table.")
        return result
    entry = registry.find(upstream) if registry is not None else None
    candidates = [node for node in nodes if node["role"] == "source" and node["object_name"] in bridges and node["kind"] == "column"]
    if not candidates:
        return result
    for node in candidates:
        node.update(bridge_project=upstream, bridge_status="unresolved")
    if entry is None or not entry["ready"]:
        for node in candidates:
            node.update(bridge_project=upstream, bridge_status="unresolved")
        result["warnings"].append(f"Upstream project {upstream} is unavailable; staging sources remain unresolved.")
        return result
    try:
        conn = open_readonly(entry["path"])
    except DatabaseUnavailable:
        for node in candidates:
            node.update(bridge_project=upstream, bridge_status="unresolved")
        result["warnings"].append(f"Upstream project {upstream} could not be opened.")
        return result
    try:
        check_schema(conn)
        targets = target_definitions(conn, upstream, catalog_cache)
        for node in candidates:
            node.update(bridge_project=upstream, bridge_status="unresolved")
            matches = []
            for target in targets:
                if target["object_name"] != node["object_name"]:
                    continue
                for column in list_target_columns(conn, upstream, target["object_id"]):
                    if column["column_name"] == node["column_name"]:
                        matches.append((target["object_id"], column["column_id"]))
            label = f"{upstream}.{node['object_name']}.{node['column_name']}"
            if len(matches) != 1:
                reason = "ambiguous" if matches else "not found"
                result["warnings"].append(f"Bridge {label} is {reason}; this branch remains unresolved.")
                continue
            object_id, column_id = matches[0]
            upstream_graph = build_target_graph(conn, upstream, object_id, column_id)
            if not upstream_graph["has_lineage"]:
                result["warnings"].append(f"Bridge {label} has no upstream lineage.")
                continue
            more_nodes, more_edges = _namespace(upstream_graph, upstream, node["node_id"])
            node.update(role="intermediate", kind=None, bridge_status="stitched")
            known = {item["node_id"] for item in nodes}
            nodes.extend(item for item in more_nodes if item["node_id"] not in known)
            edges.extend(more_edges)
            if upstream not in result["stitched_projects"]:
                result["stitched_projects"].append(upstream)
    except (sqlite3.Error, SchemaMismatch, DatabaseUnavailable):
        result["warnings"].append(f"Upstream project {upstream} could not be read completely.")
    finally:
        conn.close()
    unique_edges = {}
    for edge in edges:
        key = (edge["project"], edge["from_node"], edge["to_node"], edge["relation_id"], edge.get("condition"), edge.get("result_expression"))
        existing = unique_edges.get(key)
        if existing is None:
            unique_edges[key] = edge
        else:
            existing["step_ids"] = list(dict.fromkeys([*existing["step_ids"], *edge["step_ids"]]))
    edges = list(unique_edges.values())
    result["edges"] = edges
    by_id = {node["node_id"]: node for node in nodes}
    outgoing = defaultdict(list)
    for edge in edges:
        outgoing[edge["from_node"]].append(edge)
    distances = {"target": (0, 0)}
    try:
        order = graph_order(result)
    except ValueError:
        fallback = deepcopy(graph)
        fallback.update(stitching_enabled=True, stitched_projects=[project], warnings=["Stitching would create a cycle; showing project-local lineage."])
        return fallback
    for node_id in order:
        minimum, maximum = distances.get(node_id, (0, 0))
        by_id[node_id].update(hops_min=minimum, hops_max=maximum)
        for edge in outgoing[node_id]:
            edge["hop"] = minimum + 1
            previous = distances.get(edge["to_node"])
            distances[edge["to_node"]] = (
                minimum + 1 if previous is None else min(previous[0], minimum + 1),
                maximum + 1 if previous is None else max(previous[1], maximum + 1),
            )
    result["totals"] = {
        "nodes": len(nodes), "edges": len(edges),
        "sources": sum(node["role"] == "source" for node in nodes),
        "hops_max": max((node["hops_max"] for node in nodes), default=0),
    }
    return result


def summarize_stitched_column(column: dict, graph: dict, path_limit: int | None = PATH_PREVIEW_LIMIT) -> dict:
    nodes = {node["node_id"]: node for node in graph["nodes"]}
    outgoing = defaultdict(list)
    for edge in graph["edges"]:
        outgoing[edge["from_node"]].append(edge)
    stats = {}
    for node_id in reversed(graph_order(graph)):
        if not outgoing[node_id]:
            stats[node_id] = {node_id: (0, 0, 1, None)}
            continue
        merged = {}
        for edge in outgoing[node_id]:
            for terminal, (minimum, maximum, count, _) in stats[edge["to_node"]].items():
                old = merged.get(terminal)
                merged[terminal] = (
                    minimum + 1 if old is None else min(old[0], minimum + 1),
                    maximum + 1 if old is None else max(old[1], maximum + 1),
                    count if old is None else old[2] + count,
                    edge if old is None or minimum + 1 < old[0] else old[3],
                )
        stats[node_id] = merged

    def route_step(edge):
        node = nodes[edge["to_node"]]
        return {
            "endpoint": f"{node['object_name']}.{node['column_name']}",
            "relation_type": edge["relation_type"], "component_name": edge.get("component_name"),
            "business_process_name": edge.get("business_process_name"), "project": edge.get("project", graph["project"]),
            "bridge_project": node.get("bridge_project"), "bridge_status": node.get("bridge_status"),
            "traversal_path": edge.get("traversal_path"),
            "condition": edge.get("condition"), "result_expression": edge.get("result_expression"),
        }

    sources = []
    for terminal, (minimum, maximum, count, first) in stats.get("target", {}).items():
        node = nodes[terminal]
        route = []
        edge = first
        last = None
        while edge is not None:
            route.append(route_step(edge))
            last = edge
            edge = stats[edge["to_node"]][terminal][3]
        if last is None:
            continue
        sources.append({
            "terminal_id": terminal, "leaf_step_id": last["step_ids"][0],
            "project": last.get("project", graph["project"]),
            "column_id": node.get("column_id"),
            "object_name": node["object_name"], "column_name": node["column_name"],
            "object_type": node.get("object_type"), "kind": node.get("kind") or "column",
            "condition": node.get("condition"), "result_expression": node.get("result_expression"),
            "leaf_relation_types": sorted({item["relation_type"] for item in graph["edges"] if item["to_node"] == terminal}),
            "hops_min": minimum, "hops_max": maximum, "route_count": count, "route": route,
            "business_process_name": route[0]["business_process_name"],
            "bridge_project": node.get("bridge_project"), "bridge_status": node.get("bridge_status"),
        })

    def paths():
        stack = [("target", ())]
        while stack:
            node_id, route = stack.pop()
            if outgoing[node_id]:
                stack.extend((edge["to_node"], (*route, route_step(edge))) for edge in reversed(outgoing[node_id]))
                continue
            node = nodes[node_id]
            if route:
                yield {"object_name": node["object_name"], "column_name": node["column_name"],
                      "condition": node.get("condition"), "result_expression": node.get("result_expression"), "route": route,
                      "column_id": node.get("column_id"), "project": route[-1]["project"]}
    flags = dict(column["flags"])
    kinds = {source["kind"] for source in sources}
    flags.update(constant="constant" in kinds, function="function" in kinds, not_persisted="not_persisted" in kinds)
    flags["case_branches"] = flags["case_branches"] or any(edge["relation_type"] == "EXPRESSION" and bool(edge.get("condition")) for edge in graph["edges"])
    flags["inferred"] = flags["inferred"] or any(edge.get("confidence_class") not in (None, "Explicit") for edge in graph["edges"])
    return {
        **column, "sources": sorted(sources, key=path_source_key),
        "paths": sorted(islice(paths(), path_limit), key=path_source_key), "source_count": len(sources),
        "hops_min": min((source["hops_min"] for source in sources), default=None),
        "hops_max": max((source["hops_max"] for source in sources), default=None), "flags": flags,
    }