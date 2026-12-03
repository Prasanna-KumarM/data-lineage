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


def _summary_sheet(
    wb: Workbook, object_name: str, columns: list[dict[str, Any]],
    show_lookup_drivers: bool, fpl_feeds_by_table: dict[str, list[dict[str, Any]]],
    descriptions: dict[str, str], stitched: bool = False,
) -> None:
    """One row per complete lineage path, or a note for a column without lineage."""
    sheet = wb.active
    sheet.title = "Summary"
    headers = [
        "Target object", "Target column", "Source object", "Source column", "Expression", "Result", "Path",
        "FPL Delivery set", "Source File Name",
        "Source Business Description",
    ]
    sheet.append([*headers, "Source project"] if stitched else headers)
    for column in columns:
        sources = column["paths"] or [None]
        for source in sources:
            if source is None:
                row = [
                    object_name, column["column_name"], "No lineage", "", "", "", "", "", "",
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
                delivery_sets, source_files = _fpl_feed_columns(source.get("fpl_feeds", fpl_feeds_by_table.get(source["object_name"], [])))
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
                    source.get("business_description", descriptions.get(source.get("column_id"), "")),
                ]
            sheet.append([*row, source.get("project", "") if source else ""] if stitched else row)
            r = sheet.max_row
            sheet.cell(row=r, column=1).fill = _TARGET_FILL
            sheet.cell(row=r, column=2).fill = _TARGET_FILL
            sheet.cell(row=r, column=3).fill = _SOURCE_FILL
            sheet.cell(row=r, column=4).fill = _SOURCE_FILL
    widths = [26, 24, 30, 26, 40, 40, 90, 30, 80, 60]
    _style_sheet(sheet, [*widths, 18] if stitched else widths, description_columns=(8, 9, 10))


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
    _summary_sheet(wb, object_name, summary["columns"], show_lookup_drivers, feeds_by_table, descriptions, stitched)
    _mappings_sheet(wb, object_name, summary["columns"], feeds_by_table, descriptions, stitched)
    _steps_sheet(wb, object_name, summary["columns"], stitched)
    _legend_sheet(wb, conn, project, summary)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
