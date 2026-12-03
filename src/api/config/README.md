# Business catalog (`catalog.csv`)

The catalog translates technical project codes into the vocabulary business users
know, and decides which tables the business view of the summary page lists.

## What it does

Each row maps one project (one `outputs/<PROJECT>/lineage.db`) to:

| Column | Meaning |
| --- | --- |
| `project` | Project code = the folder name under `outputs/` (e.g. `SP_LIQ`). Required. |
| `value_chain` | Business area, e.g. `Lending`. Becomes a filter on the summary page. |
| `source_system` | The system the data is read from, e.g. `Loan IQ`. |
| `target_system` | The system the tables feed, e.g. `GFRS`. Becomes a filter on the summary page. |
| `tables` | `|`-separated whitelist of the tables shown to business users, e.g. `PAR_GFRS_TFS_TRADES\|PAR_GFRS_TFS_CHARGES`. Empty = nothing shown to business for this project. |

Effects in the UI:

- The summary landing page gets a **Business** view (the default when a catalog
  exists): only the whitelisted tables, filterable by value chain and target
  system, with the subtitle `value_chain · source_system · target_system · project`.
  The **Developer** view keeps listing every table of every project.
- The **first data row** preselects the value chain / target system filters.
- The same subtitle appears under the table name on the table summary page.

## Drift is reported, never silent

The API cross-checks the catalog against the databases and shows notes behind
the ⓘ icon:

- a whitelisted table missing from the project's database,
- a catalog row whose project has no database,
- a ready project with no catalog row (visible in the developer view only).

## How to configure it

- **Default location:** this file — `src/api/config/catalog.csv`. Edit and save;
  the API re-reads it automatically (no restart needed).
- **Override:** set the `LINEAGE_CATALOG` environment variable to another file
  path. The env var always wins.
- **Containers:** when the API image does not include this directory, mount the
  file into the container and point `LINEAGE_CATALOG` at it, e.g.
  `docker run -v ./catalog.csv:/config/catalog.csv -e LINEAGE_CATALOG=/config/catalog.csv ...`

## Optional UI Stitching

Add `upstream_project` and `bridge_tables` columns to explicitly connect a
downstream project to one upstream project. For example:

```csv
project,value_chain,source_system,target_system,tables,upstream_project,bridge_tables
GP_CLO,Lending,CLO,BEST,PAR_ACCOUNTING_ENTRIES,SP_CLO,AR_PAR_LOAN_EVENTS
SP_CLO,Lending,CLO,GFRS,PAR_GFRS_CLO_TRADES,,
```

Bridge tables are `|`-separated and do not need to be on the business whitelist.
Only terminal column sources at those tables are extended. Matching uses the
configured project database and exact table/column names, never generated IDs
or project suffixes. All matching business-process branches within a single
target definition are retained; multiple target definitions are reported as
ambiguous rather than selected automatically.

Stitching covers Summary, graph, both walkthrough views, and Excel across one boundary.
The upstream project's own stitching configuration is not followed recursively.
Project cycles, missing databases, and unresolved/ambiguous bridges produce UI
warnings. Mapping Details stays bound to each edge/source's owning database.
Composed results are rebuilt per request, so replacing an upstream database or
editing this configuration is not hidden by the downstream summary cache.

Excel uses the same composition as the Summary page and exports the complete
route set, not just the UI preview. Summary paths omit project-switch annotations
and retain the lookup-driver visibility selected on the page. Steps always retains every
mapping hop, with a Project column identifying the owning database.

Source project appears on stitched Summary and Mappings sheets. FPL Delivery
set, Source File Name, and Source Business Description are resolved from each
ultimate source's owning project database, with the existing optional FPL
database fallback for feed records. Missing metadata stays blank; it is not
inherited from a same-named downstream object or a different column. Stitching
warnings are included on the How to read sheet. Unconfigured projects retain
their existing workbook headers and project-local behavior.

## CSV Formatting

- Header row is required: `project,value_chain,source_system,target_system,tables`
- Use `|` (not commas) between tables — no quoting needed. If a value contains a
  comma, quote the cell: `"Risk, Treasury"`.
- Excel/UTF-8 BOM is handled.
- Blank lines and rows without a `project` are skipped.

## Example

```csv
project,value_chain,source_system,target_system,tables
SP_LIQ,Lending,Loan IQ,GFRS,PAR_GFRS_LIQ_TRADES
SP_TFS_TIP,Trade Finance,Ti Plus,GFRS,PAR_GFRS_TFS_TRADES|PAR_GFRS_TFS_CHARGES
SP_CLO,Lending,CLO,GFRS,PAR_GFRS_CLO_TRADES
```
