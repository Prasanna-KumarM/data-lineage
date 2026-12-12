"""Build an Excel workbook for one target table's lineage summary."""
import io
import sqlite3
import textwrap
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from lineage_api.business_descriptions import column_descriptions
from lineage_api.fpl_source_mapping import source_column_mappings

_HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
_TARGET_FILL = PatternFill("solid", fgColor="DBEAFE")
_SOURCE_FILL = PatternFill("solid", fgColor="CFFAFE")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_WRAP = Alignment(vertical="top", wrap_text=True)

# Keep these in step with the UI badges (src/ui/src/components/relationStyle.ts).
RELATION_LABEL = {
    "EXPLICIT_INATTR": "Direct mapping",
    "EXPLICIT_PATHFROM_PATHTO": "Direct mapping (path)",
    "AUTO_MAP_BY_NAME": "Auto-mapped by name",
    "TRANSFORMATION_AUTO_MAP_BY_NAME": "Transformation auto-map",
    "EXPRESSION": "Expression",
    "CONSTANT_ASSIGNMENT": "Constant",
    "ENRICHMENT_LOOKUP": "Lookup",
    "RUNTIME_FUNCTION_ASSIGNMENT": "Function",
    "NOT_PERSISTED": "Not persisted",
}

_KIND_MEANING = {
    "Column": "The lineage ends at a column of a source table or file.",
    "Constant": "The column is filled by a constant value; nothing is read from a source.",
    "Function": "The column is filled by a runtime function; nothing is read from a source.",
    "Not persisted": "The value is computed and not stored; it is not read from a source.",
}


def _label(relation_type: str) -> str:
    return RELATION_LABEL.get(relation_type, relation_type.replace("_", " ").capitalize())


def _extraction_timestamp(conn: sqlite3.Connection) -> str:
    try:
        row = conn.execute("SELECT MAX(extraction_timestamp) FROM extraction_run").fetchone()
        return row[0] or "unknown"
    except sqlite3.Error:
        return "unknown"


def _db_name(conn: sqlite3.Connection) -> str:
    try:
        return str(conn.execute("PRAGMA database_list").fetchone()[2]).rsplit("/", 1)[-1]
    except (sqlite3.Error, TypeError):
        return "unknown"


def _style_sheet(
    sheet, widths: list[int], wrap_from_row: int = 2, description_columns: tuple[int, ...] = (),
) -> None:
    for cell in sheet[1]:
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _WRAP
    sheet.freeze_panes = "A2"
    for i, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for row in sheet.iter_rows(min_row=wrap_from_row):
        for cell in row:
            cell.alignment = _WRAP
        if any(row[index - 1].value for index in description_columns):
            line_counts = [
                sum(
                    len(textwrap.wrap(line, width=widths[index - 1] - 2)) or 1
                    for line in str(row[index - 1].value or "").split("\n")
                )
                for index in range(1, len(row) + 1)
            ]
            sheet.row_dimensions[row[0].row].height = min(409, 15 * (max(line_counts) + 1))


def _lookup_path(
    target: str, route: list[dict[str, Any]], show_lookup_drivers: bool = True,
) -> CellRichText:
    lookup_index = next((index for index, step in enumerate(route) if step["relation_type"] == "ENRICHMENT_LOOKUP"), -1)
    parts = [TextBlock(InlineFont(b=True, color="1D4ED8"), target)]
    visible_route = route[:lookup_index] if not show_lookup_drivers and lookup_index >= 0 else route
    for index, step in enumerate(visible_route):
        parts.append(" ← ")
        if step["relation_type"] == "ENRICHMENT_LOOKUP":
            parts.extend([TextBlock(InlineFont(b=True, color="7B4B12"), "(Lookup)"), " ← "])
        if lookup_index >= 0 and index >= lookup_index:
            parts.append(TextBlock(InlineFont(b=True, color="8A5A16"), step["endpoint"]))
        elif index == lookup_index - 1 or index == len(route) - 1:
            parts.append(TextBlock(InlineFont(b=True, color="0E7490"), step["endpoint"]))
        else:
            parts.append(step["endpoint"])
    return CellRichText(parts)


def _fpl_feed_columns(feeds: list[dict[str, Any]]) -> tuple[str, str]:
    delivery_sets = dict.fromkeys(
        feed["delivery_set"] or f"Processing unit {feed['par_processing_unit']}"
        for feed in feeds
    )
    source_files = [feed["source_file_name"] for feed in feeds if feed["source_file_name"]]
    return "\n".join(delivery_sets), "\n".join(source_files)


def _fpl_pairs(
    feeds: list[dict[str, Any]], mappings: list[dict[str, Any]],
) -> list[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    def key(item: dict[str, Any]) -> tuple | None:
        if item.get("fpl_loader_mapping_id") is not None:
            return ("normalized", item["fpl_loader_mapping_id"], item.get("fpl_source_mapping_id"))
        if not item.get("par_source") or not item.get("par_table_name"):
            return None
        return (item["par_source"], item["par_table_name"], item["par_processing_unit"])

    feed_keys = {key(feed) for feed in feeds} - {None}
    pairs = []
    for feed in feeds:
        feed_key = key(feed)
        matched = [mapping for mapping in mappings if feed_key is not None and key(mapping) == feed_key]
        pairs.extend((feed, mapping) for mapping in (matched or [None]))
    pairs.extend((None, mapping) for mapping in mappings if key(mapping) is None or key(mapping) not in feed_keys)
    return pairs


def _source_fpl_mappings(
    conn: sqlite3.Connection, project: str, source: dict[str, Any], cache: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    if "fpl_column_mappings" in source:
        return source["fpl_column_mappings"]
    column_id = source.get("column_id")
    if not column_id or (source.get("project") and source["project"] != project):
        return []
    if column_id not in cache:
        cache[column_id] = source_column_mappings(conn, column_id)
    return cache[column_id]


def _fpl_branch_details(
    feed: dict[str, Any] | None, mapping: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    feed = feed or {}
    mapping = mapping or {}
    mapped_table = mapping.get("fpl_table_name") or mapping.get("fpl_source_table")
    feed_table = feed.get("fpl_table_name")
    mapping_version = mapping.get("fpl_table_version")
    same_table = not mapped_table or (
        bool(feed_table) and feed_table.upper() == mapped_table.upper()
        and (not mapping_version or feed.get("fpl_table_version") == mapping_version)
    )
    table = mapped_table or feed_table
    version = mapping_version or (feed.get("fpl_table_version") if same_table else None)
    filename = mapping.get("source_file_name") or (feed.get("source_file_name") if same_table else None)
    return table, version, filename


def _fpl_summary(feeds: list[dict[str, Any]], mappings: list[dict[str, Any]]) -> str:
    lines = []
    for feed, mapping in _fpl_pairs(feeds, mappings):
        table, version, filename = _fpl_branch_details(feed, mapping)
        mapping = mapping or {}
        table = table or "Not available"
        version = version if version is not None and version != "" else "Not available"
        column = mapping.get("fpl_source_column") or "Not available"
        filename = filename or "Not available"
        lines.append(f"{table}_{version}.{column} ( {filename} )")
    return "\n".join(lines)


def _summary_sheet(
    wb: Workbook, conn: sqlite3.Connection, project: str, object_name: str, columns: list[dict[str, Any]],
    show_lookup_drivers: bool, fpl_feeds_by_table: dict[str, list[dict[str, Any]]],
    descriptions: dict[str, str], stitched: bool = False,
) -> None:
    """One row per complete lineage path, or a note for a column without lineage."""
    sheet = wb.active
    sheet.title = "Summary"
    headers = [
        "Target object", "Target column", "Source object", "Source column", "Expression", "Result", "Path",
        "FPL Delivery set", "Source File Name", "FPL mappings",
        "Source Business Description",
    ]
    sheet.append([*headers, "Source project"] if stitched else headers)
    mappings_by_column: dict[str, list[dict[str, Any]]] = {}
    for column in columns:
        sources = column["paths"] or [None]
        for source in sources:
            if source is None:
                row = [
                    object_name, column["column_name"], "No lineage", "", "", "", "", "", "", "",
                    "",
                ]
            else:
                path = " ← ".join(
                    [f"{object_name}.{column['column_name']}", *(step["endpoint"] for step in source["route"])]
                )
                if show_lookup_drivers or stitched:
                    path = _lookup_path(
                        f"{object_name}.{column['column_name']}", source["route"],
                        show_lookup_drivers=show_lookup_drivers if stitched else True,
                    )
                feeds = source.get("fpl_feeds", fpl_feeds_by_table.get(source["object_name"], []))
                delivery_sets, source_files = _fpl_feed_columns(feeds)
                mappings = _source_fpl_mappings(conn, project, source, mappings_by_column)
                row = [
                    object_name,
                    column["column_name"],
                    source["object_name"],
                    source["column_name"],
                    source["condition"] or "",
                    source["result_expression"] or "",
                    path,
                    delivery_sets,
                    source_files,
                    _fpl_summary(feeds, mappings),
                    source.get("business_description", descriptions.get(source.get("column_id"), "")),
                ]
            sheet.append([*row, source.get("project", "") if source else ""] if stitched else row)
            r = sheet.max_row
            if sheet.cell(row=r, column=10).data_type == "f":
                sheet.cell(row=r, column=10).data_type = "s"
            sheet.cell(row=r, column=1).fill = _TARGET_FILL
            sheet.cell(row=r, column=2).fill = _TARGET_FILL
            sheet.cell(row=r, column=3).fill = _SOURCE_FILL
            sheet.cell(row=r, column=4).fill = _SOURCE_FILL
    widths = [26, 24, 30, 26, 40, 40, 90, 30, 80, 90, 60]
    _style_sheet(sheet, [*widths, 18] if stitched else widths, description_columns=(8, 9, 10, 11))


def _mappings_sheet(
    wb: Workbook, object_name: str, columns: list[dict[str, Any]],
    fpl_feeds_by_table: dict[str, list[dict[str, Any]]],
    descriptions: dict[str, str], stitched: bool = False,
) -> None:
    """One row per distinct target column / ultimate source combination."""
    sheet = wb.create_sheet("Mappings")
    headers = [
        "Target object", "Target column", "Source object", "Source column", "FPL Delivery set", "Source File Name",
        "Source Business Description",
    ]
    sheet.append([*headers, "Source project", "Expression", "Result"] if stitched else headers)
    seen: set[tuple[str, ...]] = set()
    for column in columns:
        for source in column["sources"]:
            row = (object_name, column["column_name"], source["object_name"], source["column_name"])
            key = (*row, source.get("project") or "", source.get("condition") or "", source.get("result_expression") or "") if stitched else row
            if key not in seen:
                seen.add(key)
                delivery_sets, source_files = _fpl_feed_columns(source.get("fpl_feeds", fpl_feeds_by_table.get(source["object_name"], [])))
                values = (
                    *row, delivery_sets, source_files,
                    source.get("business_description", descriptions.get(source.get("column_id"), "")),
                )
                sheet.append((
                    *values, source.get("project", ""), source.get("condition") or "", source.get("result_expression") or "",
                ) if stitched else values)
    widths = [30, 26, 30, 26, 30, 80, 60]
    _style_sheet(sheet, [*widths, 18, 40, 40] if stitched else widths, description_columns=(5, 6, 7))


def _fpl_details_sheet(
    wb: Workbook, conn: sqlite3.Connection, project: str, object_name: str, columns: list[dict[str, Any]],
    fpl_feeds_by_table: dict[str, list[dict[str, Any]]],
) -> None:
    sheet = wb.create_sheet("FPL details")
    sheet.append([
        "Target object", "Target column", "Source object", "Source column", "Source project",
        "FPL interface ID", "FPL table", "FPL table version", "FPL column", "Input file pattern",
        "Feed status", "Mapping kind", "Mapping status", "Branch", "Expression",
    ])
    seen: set[tuple[str, ...]] = set()
    mappings_by_column: dict[str, list[dict[str, Any]]] = {}
    for column in columns:
        for source in column["sources"]:
            identity = (
                column["column_name"], source.get("project") or project, source.get("column_id") or "",
                source["object_name"], source["column_name"],
            )
            if identity in seen:
                continue
            seen.add(identity)
            feeds = source.get("fpl_feeds", fpl_feeds_by_table.get(source["object_name"], []))
            mappings = _source_fpl_mappings(conn, project, source, mappings_by_column)
            for feed, mapping in _fpl_pairs(feeds, mappings):
                table, version, filename = _fpl_branch_details(feed, mapping)
                feed = feed or {}
                mapping = mapping or {}
                sheet.append([
                    object_name, column["column_name"], source["object_name"], source["column_name"], identity[1],
                    feed.get("delivery_set") if feed else mapping.get("delivery_set"),
                    table, version, mapping.get("fpl_source_column"), filename,
                    feed.get("match_status"), mapping.get("mapping_kind"), mapping.get("mapping_status"),
                    mapping.get("branch_index"), mapping.get("expression"),
                ])
                for cell in sheet[sheet.max_row]:
                    if cell.data_type == "f":
                        cell.data_type = "s"
    _style_sheet(sheet, [26, 24, 30, 26, 20, 24, 28, 16, 28, 60, 16, 18, 18, 10, 50], description_columns=(10, 15))
    sheet.auto_filter.ref = sheet.dimensions


def _steps_sheet(wb: Workbook, object_name: str, columns: list[dict[str, Any]], stitched: bool = False) -> None:
    """One row per hop: target column -> hop 1 -> hop 2 -> ... -> ultimate source."""
    sheet = wb.create_sheet("Steps")
    headers = ["Target table", "Target column", "Ultimate source", "Hop", "From", "To", "Mapping kind", "Component", "Business process", "EXPR (driving)", "OUTPUT (result)", "Traversal path"]
    sheet.append([*headers, "Project"] if stitched else headers)
    for column in columns:
        for source in column["paths"]:
            route = source["route"]
            terminal = f"{source['object_name']}.{source['column_name']}"
            for index, step in enumerate(route):
                is_leaf = index == len(route) - 1
                values = [
                    object_name,
                    column["column_name"],
                    terminal,
                    index + 1,
                    step["endpoint"],
                    route[index - 1]["endpoint"] if index else f"{object_name}.{column['column_name']}",
                    _label(step["relation_type"]),
                    step["component_name"] or "",
                    step["business_process_name"] or "",
                    (step.get("condition") or "") if stitched else (source["condition"] or "") if is_leaf else "",
                    (step.get("result_expression") or "") if stitched else (source["result_expression"] or "") if is_leaf else "",
                    (step.get("traversal_path") or "") if step["relation_type"] == "ENRICHMENT_LOOKUP" else "",
                ]
                sheet.append([*values, step.get("project", "")] if stitched else values)
                r = sheet.max_row
                if index == 0:
                    sheet.cell(row=r, column=6).fill = _TARGET_FILL
                if is_leaf:
                    sheet.cell(row=r, column=5).fill = _SOURCE_FILL
    widths = [26, 24, 36, 6, 36, 36, 22, 24, 30, 40, 40, 90]
    _style_sheet(sheet, [*widths, 18] if stitched else widths)


_RELATION_MEANING = {
    "EXPLICIT_INATTR": "A column mapped directly in Aptitude (attribute to attribute).",
    "EXPLICIT_PATHFROM_PATHTO": "A direct mapping resolved through a path-from / path-to reference.",
    "AUTO_MAP_BY_NAME": "Aptitude matched the columns automatically because they share a name.",
    "TRANSFORMATION_AUTO_MAP_BY_NAME": "An automatic name match inside a transformation.",
    "EXPRESSION": "The value is computed by an expression; see the EXPR and OUTPUT columns.",
    "CONSTANT_ASSIGNMENT": "The mapping writes a fixed constant value.",
    "ENRICHMENT_LOOKUP": "The value is read through an enrichment lookup.",
    "RUNTIME_FUNCTION_ASSIGNMENT": "The value comes from a runtime function, such as SYSDATE.",
    "NOT_PERSISTED": "The attribute exists in the EDF but no mapping populates it.",
}

_GLOSSARY = [
    ("Ultimate source", "The furthest point upstream: a column nothing else feeds in this lineage, or a constant/function."),
    ("Hop", "One mapping step. Hop 1 reads the target column; the last hop reads the ultimate source."),
    ("Hops", "The number of hops between the target column and the ultimate source. A range (for example 2–4 hops) means the paths differ in length."),
    ("N mappings", "A path written by more than one mapping (same endpoints, different relation/component). The count names how many."),
    ("EXPR", "The driving expression: the condition that decides whether the mapping applies."),
    ("OUTPUT", "The result expression: how the value is computed."),
    ("Source Business Description", "The MATCHED data-model description of the ultimate source column, matched by canonical column ID. Blank when unavailable."),
    ("FPL mappings", "Each line combines the FPL table, version, column and input file pattern for a source feed. Mapping statuses and expressions are on the FPL details sheet."),
    ("Traversal path", "The stored objects and references a lookup goes through. Shown only for Lookup mappings; blank for other mapping kinds or when no lookup traversal was recorded."),
    ("Business process", "The process that wrote the mapping. Zone-wise feeds of one table appear as one Business Process per zone."),
]


def _legend_sheet(wb: Workbook, conn: sqlite3.Connection, project: str, summary: dict[str, Any]) -> None:
    sheet = wb.create_sheet("How to read")
    rows = [
        ("Project", project),
        ("Database", _db_name(conn)),
        ("Extracted at", _extraction_timestamp(conn)),
        ("", ""),
        ("Summary sheet", "One row per lineage path from a target column to an ultimate source."),
        ("Mappings sheet", "Distinct target column / ultimate source pairs, with FPL feed details and business descriptions."),
        ("FPL details sheet", "One row per FPL feed and mapped column branch for each target and ultimate source; interface ID is the delivery set."),
        ("Steps sheet", "One row per hop of each lineage path. 'From' is the column being read; 'To' is what it feeds."),
        ("", ""),
        ("Glossary", ""),
        *_GLOSSARY,
        ("", ""),
        ("Mapping kinds", ""),
        *[(_label(k), _RELATION_MEANING[k]) for k in RELATION_LABEL],
        ("", ""),
        ("Source types", ""),
        *[(label, _KIND_MEANING[label]) for label in _KIND_MEANING],
    ]
    for pair in rows:
        sheet.append(list(pair))
    if summary.get("stitching_enabled"):
        sheet.append(["Lineage projects", " → ".join(summary.get("stitched_projects", [project]))])
        sheet.append(["Staging", "The same persisted column across configured project databases. Crossing a staging boundary adds no mapping hop."])
        sheet.append(["Project columns", "Source project identifies the ultimate source database; Project on Steps identifies the mapping's owning database."])
        for warning in dict.fromkeys(summary.get("warnings", [])):
            sheet.append(["Stitching warning", warning])
    sheet.column_dimensions["A"].width = 34
    sheet.column_dimensions["B"].width = 110
    for row in sheet.iter_rows():
        for cell in row:
            cell.alignment = _WRAP


def build_table_workbook(
    conn: sqlite3.Connection, project: str, object_name: str, summary: dict[str, Any],
    *, show_lookup_drivers: bool = False, fpl_feeds_by_table: dict[str, list[dict[str, Any]]] | None = None,
) -> bytes:
    wb = Workbook()
    feeds_by_table = fpl_feeds_by_table or {}
    column_ids = set()
    for column in summary["columns"]:
        for source in [*column["sources"], *column["paths"]]:
            if source.get("column_id"):
                column_ids.add(source["column_id"])
    descriptions = column_descriptions(conn, column_ids)
    stitched = bool(summary.get("stitching_enabled"))
    _summary_sheet(wb, conn, project, object_name, summary["columns"], show_lookup_drivers, feeds_by_table, descriptions, stitched)
    _mappings_sheet(wb, object_name, summary["columns"], feeds_by_table, descriptions, stitched)
    _fpl_details_sheet(wb, conn, project, object_name, summary["columns"], feeds_by_table)
    _steps_sheet(wb, object_name, summary["columns"], stitched)
    _legend_sheet(wb, conn, project, summary)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
