"""Steps of one root target column, linked by endpoint instead of path_id."""
import sqlite3
from typing import Iterable


class StepGraph:
    """The children of a step are the steps one level deeper, in the same Business Process,
    whose target endpoint is this step's source endpoint. A step flagged terminal has none."""

    def __init__(self, steps: Iterable[sqlite3.Row]) -> None:
        self.steps = list(steps)
        self.by_id = {s["step_id"]: s for s in self.steps}
        self._index: dict[tuple, list[str]] = {}
        for s in self.steps:
            key = (s["business_process_id"], s["lineage_level"], s["target_object_id"], s["target_column_id"])
            self._index.setdefault(key, []).append(s["step_id"])

    def kids_of(self, step: sqlite3.Row) -> list[str]:
        if step["is_terminal"]:
            return []
        key = (step["business_process_id"], step["lineage_level"] + 1, step["source_object_id"], step["source_column_id"])
        return self._index.get(key, [])

    def root_ids(self) -> list[str]:
        return [s["step_id"] for s in self.steps if s["lineage_level"] == 0]

    def reachable(self) -> set[str]:
        """Steps reachable from a root; a step flagged terminal hides its descendants."""
        seen: set[str] = set()
        stack = self.root_ids()
        while stack:
            step_id = stack.pop()
            if step_id not in seen:
                seen.add(step_id)
                stack.extend(self.kids_of(self.by_id[step_id]))
        return seen

    def bottom_up(self) -> list[str]:
        ordered = []
        seen = set()
        pending = [(root, False) for root in reversed(self.root_ids())]
        while pending:
            step_id, expanded = pending.pop()
            if expanded:
                ordered.append(step_id)
                continue
            if step_id in seen:
                continue
            seen.add(step_id)
            pending.append((step_id, True))
            pending.extend((child, False) for child in self.kids_of(self.by_id[step_id]))
        return ordered


class InvocationGraph(StepGraph):
    """Connect called-process input leaves to verified pre-call mappings in the caller."""

    def __init__(self, steps, conn: sqlite3.Connection):
        super().__init__(steps)
        self._links = {}
        self._consumed = set()
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='business_process_invocation'").fetchone() is None:
            return
        invocations = conn.execute(
            """SELECT calling_business_process_id,referenced_business_process_id,call_component_id
               FROM business_process_invocation WHERE resolution_status='RESOLVED'"""
        ).fetchall()
        by_called = {}
        called_by = {}
        for caller, called, component in invocations:
            by_called.setdefault(called, []).append((caller, component))
            called_by.setdefault(caller, []).append(called)
        connections = {}
        for process, source, target in conn.execute(
            "SELECT business_process_id,from_component_id,to_component_id FROM component_connection"
        ):
            connections.setdefault((process, source), []).append(target)

        def feeds_call(process, source, target):
            pending = [source]
            seen = set()
            while pending:
                current = pending.pop()
                if current == target:
                    return True
                if current not in seen:
                    seen.add(current)
                    pending.extend(connections.get((process, current), []))
            return False

        roots = [self.by_id[root] for root in super().root_ids()]
        reachable = super().reachable()
        for step in self.steps:
            calls = by_called.get(step['business_process_id'], [])
            if step['step_id'] not in reachable or len(calls) != 1 or super().kids_of(step) or step['is_terminal']:
                continue
            caller, component = calls[0]
            pending = [step['business_process_id']]
            visited = set()
            while pending:
                current = pending.pop()
                if current not in visited:
                    visited.add(current)
                    pending.extend(called_by.get(current, []))
            if caller in visited:
                continue
            candidates = [root for root in roots
                          if root['business_process_id'] == caller
                          and root['target_object_id'] == step['source_object_id']
                          and root['target_column_id'] == step['source_column_id']
                          and feeds_call(caller, root['component_id'], component)]
            for root in candidates:
                pending = [root['step_id']]
                seen = set()
                while pending:
                    current = pending.pop()
                    if current in seen:
                        continue
                    seen.add(current)
                    pending.extend(self.kids_of(self.by_id[current]))
                if step['step_id'] in seen:
                    continue
                self._links.setdefault(step['step_id'], []).append(root['step_id'])
                self._consumed.add(root['step_id'])

    def kids_of(self, step):
        return self._links.get(step['step_id'], super().kids_of(step))

    def root_ids(self):
        return [root for root in super().root_ids() if root not in self._consumed]

    @property
    def composed(self):
        return bool(self._links)


def invocation_graph(conn, pairs):
    filters = ' OR '.join('(s.business_process_id=? AND s.root_target_object_id=? AND s.root_target_column_id=?)'
                          for _ in pairs)
    rows = conn.execute(
        f"""SELECT s.*,o.object_type FROM business_lineage_step s
            LEFT JOIN canonical_object o ON o.object_id=s.source_object_id
            WHERE {filters}""", [value for pair in pairs for value in pair]
    ).fetchall() if pairs else []
    return InvocationGraph(rows, conn)


def invocation_graph_for_step(conn, step_id):
    pairs = conn.execute(
        """SELECT DISTINCT s.business_process_id,s.root_target_object_id,s.root_target_column_id
           FROM business_lineage_step s JOIN business_lineage_step p
             ON s.root_target_object_id=p.root_target_object_id
            AND s.root_target_column_id=p.root_target_column_id
           WHERE p.step_id=?""", (step_id,)
    ).fetchall()
    return invocation_graph(conn, pairs)
