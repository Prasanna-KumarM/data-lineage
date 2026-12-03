# Minimal Two-Project Stitching Sample

Export metadata only, within the transfer rules applicable to the office laptop.
No database copy or business transaction data is needed. The queries below are
for SQLite. Export each result as UTF-8 CSV with column headers, including empty
results. Keep the two databases' exports in separate folders.

Use either pair:

| Downstream Database | Upstream Database |
| --- | --- |
| GP_LEND | SP_LIQ |
| GP_CLO | SP_CLO |

For upstream lineage tracing, begin with a final target in the downstream
database. Its terminal source must match a target column in the upstream database.

## 1. Find a Candidate Bridge

Open the downstream database. Attach the upstream database using its actual
office-laptop path. This reads it locally; it does not transfer or modify it.
The example uses GP_CLO as the main database and SP_CLO as the attachment.

```sql
ATTACH DATABASE '/actual/path/to/outputs/SP_CLO/lineage.db' AS upstream;

SELECT DISTINCT
    d.root_target_object_name AS downstream_target,
    d.root_target_column_name AS downstream_column,
    d.root_target_object_id AS downstream_object_id,
    d.root_target_column_id AS downstream_column_id,
    d.source_object_name AS bridge_table,
    d.source_column_name AS bridge_column,
    u.root_target_object_id AS upstream_object_id,
    u.root_target_column_id AS upstream_column_id,
    dp.project_name AS downstream_step_project,
    up.project_name AS upstream_step_project
FROM main.business_lineage_step d
JOIN main.business_process dp
  ON dp.business_process_id = d.business_process_id
JOIN upstream.business_lineage_step u
  ON u.root_target_object_name = d.source_object_name
 AND u.root_target_column_name = d.source_column_name
 AND u.lineage_level = 0
JOIN upstream.business_process up
  ON up.business_process_id = u.business_process_id
WHERE d.relation_type NOT IN (
    'CONSTANT_ASSIGNMENT', 'RUNTIME_FUNCTION_ASSIGNMENT', 'NOT_PERSISTED'
)
AND (
    d.is_terminal = 1 OR NOT EXISTS (
        SELECT 1 FROM main.business_lineage_step child
        WHERE child.business_process_id = d.business_process_id
          AND child.root_target_object_id = d.root_target_object_id
          AND child.root_target_column_id = d.root_target_column_id
          AND child.lineage_level = d.lineage_level + 1
          AND child.target_object_id = d.source_object_id
          AND child.target_column_id = d.source_column_id
    )
)
ORDER BY downstream_target, downstream_column, bridge_table, bridge_column,
         upstream_object_id
LIMIT 30;
```

For GP_LEND/SP_LIQ, change only the attachment path. Do not assume the bridge
table is called CM_PAR_LOAN_EVENTS; use the table/column actually returned.
Export this result as `bridge_candidates.csv`, and choose one candidate row.
Prefer a candidate whose upstream side has several mappings or sources, so the
sample exercises graph convergence/divergence. Multiple different upstream object
IDs for the same name are useful ambiguity evidence; do not silently combine them.

This discovery is deliberately not filtered by business-process project name:
an invoked process can belong to a shared project inside the same database.

If ATTACH is unavailable in the office SQL client, export these two small lists
instead. We can identify the candidate from the matching table/column names here.

```sql
-- Run in the downstream database; export downstream_endpoints.csv.
SELECT DISTINCT root_target_object_id, root_target_column_id,
       root_target_object_name, root_target_column_name,
       source_object_name, source_column_name
FROM business_lineage_step
WHERE relation_type NOT IN (
    'CONSTANT_ASSIGNMENT', 'RUNTIME_FUNCTION_ASSIGNMENT', 'NOT_PERSISTED'
)
ORDER BY root_target_object_name, root_target_column_name;

-- Run in the upstream database; export upstream_targets.csv.
SELECT DISTINCT root_target_object_id, root_target_column_id,
       root_target_object_name, root_target_column_name
FROM business_lineage_step
WHERE lineage_level = 0
ORDER BY root_target_object_name, root_target_column_name;
```

## 2. Scope One Column in Each Database

Run the following setup independently in each database, in the same SQL session
as its exports. TEMP views do not modify the stored extraction data.

In the downstream database, replace the two placeholders with the chosen row's
`downstream_object_id` and `downstream_column_id`. In the upstream database,
use its `upstream_object_id` and `upstream_column_id` instead.

Keep every step for that target column, including every path and business
process. Do not add a path_id, terminal, or project-name filter to this selection.

```sql
CREATE TEMP VIEW export_steps AS
SELECT * FROM main.business_lineage_step
WHERE root_target_object_id = 'REPLACE_OBJECT_ID'
  AND root_target_column_id = 'REPLACE_COLUMN_ID';

CREATE TEMP VIEW export_contributors AS
SELECT c.* FROM main.business_lineage_step_contributor c
WHERE c.step_id IN (SELECT step_id FROM export_steps);

CREATE TEMP VIEW export_relations AS
SELECT r.* FROM main.column_relation r
WHERE r.relation_id IN (
    SELECT relation_id FROM export_steps
    UNION SELECT relation_id FROM export_contributors
);

CREATE TEMP VIEW export_dependencies AS
SELECT d.* FROM main.expression_dependency d
WHERE d.relation_id IN (SELECT relation_id FROM export_relations);

CREATE TEMP VIEW export_components AS
SELECT c.* FROM main.component c
WHERE c.component_id IN (
    SELECT component_id FROM export_steps
    UNION SELECT component_id FROM export_relations
    UNION SELECT component_id FROM export_dependencies
)
OR (
    c.component_type = 'AptitudeServiceTarget'
    AND c.referenced_element_type = 'Target'
    AND c.referenced_element_name IN (
        SELECT root_target_object_name FROM export_steps
    )
);

CREATE TEMP VIEW export_columns AS
SELECT c.* FROM main.canonical_column c
WHERE c.column_id IN (
    SELECT root_target_column_id FROM export_steps
    UNION SELECT source_column_id FROM export_steps
    UNION SELECT target_column_id FROM export_steps
    UNION SELECT source_column_id FROM export_relations
    UNION SELECT target_column_id FROM export_relations
    UNION SELECT operand_column_id FROM export_dependencies
);

CREATE TEMP VIEW export_objects AS
SELECT o.* FROM main.canonical_object o
WHERE o.object_id IN (
    SELECT object_id FROM export_columns
    UNION SELECT root_target_object_id FROM export_steps
    UNION SELECT source_object_id FROM export_relations
    UNION SELECT target_object_id FROM export_relations
    UNION SELECT operand_object_id FROM export_dependencies
);
```

If `business_lineage_step_contributor` is absent, replace only the definition of
`export_contributors` with the following empty view. Do not create a persistent
table or fabricate contributor records.

```sql
CREATE TEMP VIEW export_contributors AS
SELECT step_id, relation_id FROM export_steps WHERE 0;
```

## 3. Export Each Result Separately

First run this preflight in each session. Every count should be zero. Nonzero
counts mean the office database itself lacks required support rows for this
slice; send the result rather than guessing records or disabling constraints.

```sql
SELECT 'Missing lineage relations' AS problem, COUNT(*) AS missing_count
FROM export_steps s
LEFT JOIN main.column_relation r ON r.relation_id=s.relation_id
WHERE r.relation_id IS NULL
UNION ALL
SELECT 'Missing canonical columns', COUNT(*)
FROM (
    SELECT root_target_column_id AS column_id FROM export_steps
    UNION SELECT source_column_id FROM export_steps
    UNION SELECT target_column_id FROM export_steps
    UNION SELECT source_column_id FROM export_relations
    UNION SELECT target_column_id FROM export_relations
    UNION SELECT operand_column_id FROM export_dependencies
) required
LEFT JOIN main.canonical_column c ON c.column_id=required.column_id
WHERE required.column_id IS NOT NULL AND c.column_id IS NULL;
```

Run each SELECT independently, exporting it under the indicated filename.

```sql
-- business_lineage_step.csv
SELECT * FROM export_steps ORDER BY path_id, lineage_level, step_id;

-- business_lineage_step_contributor.csv
SELECT * FROM export_contributors ORDER BY step_id, relation_id;

-- column_relation.csv
SELECT * FROM export_relations ORDER BY relation_id;

-- expression_dependency.csv
SELECT * FROM export_dependencies ORDER BY expression_dependency_id;

-- component.csv
SELECT * FROM export_components ORDER BY component_id;

-- business_process.csv
SELECT * FROM main.business_process
WHERE business_process_id IN (
    SELECT business_process_id FROM export_steps
    UNION SELECT business_process_id FROM export_components
)
ORDER BY business_process_id;

-- canonical_column.csv
SELECT * FROM export_columns ORDER BY column_id;

-- canonical_object.csv
SELECT * FROM export_objects ORDER BY object_id;

-- canonical_confidence.csv
SELECT * FROM main.canonical_confidence
WHERE relation_id IN (SELECT relation_id FROM export_relations)
ORDER BY relation_id;

-- schema.csv: definitions only, not rows from other tables.
SELECT name, sql FROM main.sqlite_master
WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
ORDER BY name;

-- scope_check.csv
SELECT root_target_object_name, root_target_column_name,
       business_process_id, business_process_name,
       COUNT(*) AS step_count, COUNT(DISTINCT path_id) AS path_count,
       MIN(lineage_level) AS first_level, MAX(lineage_level) AS last_level
FROM export_steps
GROUP BY root_target_object_id, root_target_column_id,
         business_process_id, business_process_name;
```

## 4. Check for Additional Referenced Metadata

The core exports are the minimum application-facing slice, not necessarily a
complete foreign-key closure for every extractor schema. Export the following
small check as `reference_check.csv` from each session:

```sql
SELECT relation_id, component_id, path_step_id, connection_id, expression_id
FROM export_relations
WHERE path_step_id IS NOT NULL OR connection_id IS NOT NULL;
```

If it is empty, the relations have no path-step/connection references to supply.
If it has rows, include the directly referenced path and connection records:

```sql
-- lineage_path_step.csv
SELECT * FROM main.lineage_path_step
WHERE path_step_id IN (SELECT path_step_id FROM export_relations);

-- lineage_path.csv
SELECT * FROM main.lineage_path
WHERE path_id IN (
    SELECT path_id FROM main.lineage_path_step
    WHERE path_step_id IN (SELECT path_step_id FROM export_relations)
);

-- component_connection.csv
SELECT * FROM main.component_connection
WHERE connection_id IN (
    SELECT connection_id FROM export_relations
    UNION
    SELECT incoming_connection_id FROM main.lineage_path_step
    WHERE path_step_id IN (SELECT path_step_id FROM export_relations)
    UNION
    SELECT outgoing_connection_id FROM main.lineage_path_step
    WHERE path_step_id IN (SELECT path_step_id FROM export_relations)
);
```

These extra records can reference additional ports, components, or processes.
Bring their query results and schema back before we import; we will identify any
remaining support records rather than disabling foreign keys or inventing data.
Likewise, if the selected root is owned by an invoked/shared process, include its
relevant `business_process_invocation` rows when that table exists:

```sql
-- business_process_invocation.csv
SELECT * FROM main.business_process_invocation
WHERE calling_business_process_id IN (
    SELECT business_process_id FROM export_steps
)
OR referenced_business_process_id IN (
    SELECT business_process_id FROM export_components
);
```

The invocation export can also require the referenced/calling process and call
component records; the schema and IDs will let us request just those if missing.

## Deliverable

Send `bridge_candidates.csv` and two distinctly named groups of CSV results,
for example `GP_CLO/` and `SP_CLO/`. Retain the original IDs, casing, expressions,
and NULL values. An empty table should still have its CSV headers; mention any
optional tables that do not exist.

FPL feeds and data-model descriptions are not required for the initial stitching
test. The first acceptance check is one downstream target column whose routes
reach the selected bridge column and then continue to the upstream sources,
without dropping business-process branches or counting the bridge as a fake hop.