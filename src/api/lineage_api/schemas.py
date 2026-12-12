"""Typed response schemas; the frontend contract is independent of SQLite table layout."""
from typing import Literal, Optional

from pydantic import BaseModel


class ProjectOut(BaseModel):
    project_name: str
    folder: Optional[str] = None
    # Only sent when a project's database exists but cannot be used yet.
    ready: Optional[bool] = None
    problem: Optional[str] = None
    # Only sent (false) for projects reachable only through continuation, not as a start point.
    startable: Optional[bool] = None
    # Application name shown instead of the project code, when configured.
    application: Optional[str] = None
    # Business catalog mapping (src/api/config/catalog.csv), when listed there.
    value_chain: Optional[str] = None
    source_system: Optional[str] = None
    target_system: Optional[str] = None
    business_tables: Optional[list[str]] = None
    # Row position in the catalog CSV; the UI preselects the first row's filters.
    catalog_order: Optional[int] = None
    # Warnings when the catalog and the databases disagree.
    catalog_notes: Optional[list[str]] = None
    upstream_project: Optional[str] = None
    bridge_tables: Optional[list[str]] = None


class AnalysisStatsOut(BaseModel):
    business_processes: int
    components: int
    mappings: int
    lineage_paths: int
    target_columns: int
    target_columns_with_lineage: int


class BusinessProcessOut(BaseModel):
    business_process_id: Optional[str] = None
    business_process_name: Optional[str] = None


class TargetObjectOut(BaseModel):
    object_id: str
    object_name: str
    source_project: Optional[str] = None
    business_processes: list[BusinessProcessOut]
    column_count: int


class TargetColumnOut(BaseModel):
    column_id: str
    column_name: str
    step_count: int


class ChoiceOut(BaseModel):
    step_id: str
    relation_id: str
    relation_type: str
    source_object_id: str
    source_column_id: str
    source_object_name: str
    source_column_name: str
    target_object_id: str
    target_column_id: str
    target_object_name: str
    target_column_name: str
    component_id: Optional[str] = None
    component_name: Optional[str] = None
    component_type: Optional[str] = None
    business_process_id: Optional[str] = None
    business_process_name: Optional[str] = None
    confidence_class: Optional[str] = None
    confidence_reason_code: Optional[str] = None
    traversal_path: Optional[str] = None
    driving_expression: Optional[str] = None
    result_expression: Optional[str] = None
    expression_id: Optional[str] = None
    lineage_level: int
    is_terminal: bool
    has_more_upstream: bool
    upstream_choice_count: int
    contributor_count: int = 1
    contributor_components: list[str] = []


class UpstreamOut(BaseModel):
    choices: list[ChoiceOut]


class TerminalSourceOut(BaseModel):
    terminal_id: str
    leaf_step_id: Optional[str] = None
    object_id: str
    column_id: str
    object_name: str
    column_name: str
    object_type: Optional[str] = None
    condition: Optional[str] = None
    result_expression: Optional[str] = None
    leaf_relation_types: list[str]


class UltimateSourcesOut(BaseModel):
    project: str
    object_id: str
    column_id: str
    step_id: Optional[str] = None
    terminal_sources: list[TerminalSourceOut]


class ContinuationOut(BaseModel):
    """A project where an ultimate source continues as a target column."""
    project: str
    object_id: str
    column_id: str


class RemainingDepthOut(BaseModel):
    step_id: str
    is_terminal: bool
    remaining_hops_exact: Optional[int] = None
    remaining_hops_min: int
    remaining_hops_max: int


class EndpointOut(BaseModel):
    object_id: Optional[str] = None
    object_name: Optional[str] = None
    object_type: Optional[str] = None
    column_id: Optional[str] = None
    column_name: Optional[str] = None
    business_description: Optional[str] = None


class ComponentOut(BaseModel):
    component_id: Optional[str] = None
    component_name: Optional[str] = None
    component_type: Optional[str] = None


class ConfidenceOut(BaseModel):
    confidence_class: Optional[str] = None
    reason_code: Optional[str] = None
    reason: Optional[str] = None


class DependencyOut(BaseModel):
    operand_order: Optional[int] = None
    object_id: Optional[str] = None
    column_id: Optional[str] = None
    object_name: Optional[str] = None
    object_type: Optional[str] = None
    column_name: Optional[str] = None


class PersistenceOut(BaseModel):
    status: str
    reason_code: Optional[str] = None
    reason: Optional[str] = None


class RelationDetailOut(BaseModel):
    relation_id: str
    relation_type: str
    source: EndpointOut
    target: EndpointOut
    component: ComponentOut
    business_process: BusinessProcessOut
    confidence: ConfidenceOut
    traversal_path: Optional[str] = None
    expression_id: Optional[str] = None
    driving_expression: Optional[str] = None
    result_expression: Optional[str] = None
    dependencies: list[DependencyOut]
    persistence: Optional[PersistenceOut] = None
    step_ids: list[str]


class ContributorOut(BaseModel):
    """One mapping that populates a shared step."""
    relation_id: str
    relation_type: str
    driving_expression: Optional[str] = None
    result_expression: Optional[str] = None
    component_id: Optional[str] = None
    component_name: Optional[str] = None
    component_type: Optional[str] = None
    business_process_name: Optional[str] = None


class FPLSourceFeedOut(BaseModel):
    par_processing_unit: int
    delivery_set: Optional[str] = None
    portal_view_name: Optional[str] = None
    fpl_table_name: Optional[str] = None
    fpl_table_version: Optional[str] = None
    source_file_name: Optional[str] = None
    match_status: str
    par_source: Optional[str] = None
    par_table_name: Optional[str] = None
    fpl_interface_id: Optional[str] = None
    fpl_loader_mapping_id: Optional[int] = None
    fpl_source_mapping_id: Optional[int] = None


class FPLSourceColumnMappingOut(BaseModel):
    mapping_id: str
    par_processing_unit: int
    delivery_set: Optional[str] = None
    portal_view_name: str
    fpl_source_table: Optional[str] = None
    fpl_source_column: Optional[str] = None
    fpl_table_name: Optional[str] = None
    fpl_table_version: Optional[str] = None
    source_file_name: Optional[str] = None
    feed_match_status: Optional[str] = None
    fpl_loader_mapping_id: Optional[int] = None
    fpl_source_mapping_id: Optional[int] = None
    expression: Optional[str] = None
    mapping_kind: Optional[str] = None
    mapping_status: str
    branch_index: Optional[int] = None
    output_ordinal: Optional[int] = None
    par_source: Optional[str] = None
    par_table_name: Optional[str] = None


class StepDetailOut(RelationDetailOut):
    step_id: str
    path_id: str
    lineage_level: int
    hop_count: Optional[int] = None
    contributors: list[ContributorOut] = []
    fpl_source_feeds: list[FPLSourceFeedOut] = []
    fpl_source_column_mappings: list[FPLSourceColumnMappingOut] = []


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorOut(BaseModel):
    error: ErrorBody


class RouteStepOut(BaseModel):
    endpoint: str
    relation_type: str
    component_name: Optional[str] = None
    business_process_name: Optional[str] = None
    project: Optional[str] = None
    bridge_project: Optional[str] = None
    bridge_status: Optional[str] = None


class SummarySourceOut(BaseModel):
    terminal_id: str
    leaf_step_id: Optional[str] = None
    project: Optional[str] = None
    bridge_project: Optional[str] = None
    bridge_status: Optional[str] = None
    object_name: str
    column_name: str
    object_type: Optional[str] = None
    kind: Literal["column", "constant", "function", "not_persisted"]
    condition: Optional[str] = None
    result_expression: Optional[str] = None
    leaf_relation_types: list[str]
    business_process_name: Optional[str] = None
    hops_min: int
    hops_max: int
    route_count: int
    route: list[RouteStepOut]


class SummaryPathOut(BaseModel):
    object_name: str
    column_name: str
    condition: Optional[str] = None
    result_expression: Optional[str] = None
    route: list[RouteStepOut]


class SummaryFlagsOut(BaseModel):
    constant: bool
    function: bool
    not_persisted: bool
    case_branches: bool
    inferred: bool


class SummaryColumnOut(BaseModel):
    column_id: str
    column_name: str
    has_lineage: bool
    source_count: int
    hops_min: Optional[int] = None
    hops_max: Optional[int] = None
    flags: SummaryFlagsOut
    sources: list[SummarySourceOut]
    paths: list[SummaryPathOut]


class SummaryTotalsOut(BaseModel):
    columns: int
    with_lineage: int


class TableSummaryOut(BaseModel):
    object: TargetObjectOut
    totals: SummaryTotalsOut
    columns: list[SummaryColumnOut]
    stitching_enabled: bool = False
    stitched_projects: list[str] = []
    warnings: list[str] = []


class GraphNodeOut(BaseModel):
    node_id: str
    role: Literal["target", "intermediate", "source"]
    object_name: str
    column_name: str
    object_type: Optional[str] = None
    kind: Optional[Literal["column", "constant", "function", "not_persisted"]] = None
    condition: Optional[str] = None
    result_expression: Optional[str] = None
    hops_min: int
    hops_max: int
    project: Optional[str] = None
    bridge_project: Optional[str] = None
    bridge_status: Optional[str] = None


class GraphEdgeOut(BaseModel):
    edge_id: str
    from_node: str
    to_node: str
    relation_id: str
    step_ids: list[str]
    relation_type: str
    component_name: Optional[str] = None
    condition: Optional[str] = None
    result_expression: Optional[str] = None
    hop: int
    project: Optional[str] = None
    business_process_name: Optional[str] = None


class GraphTotalsOut(BaseModel):
    nodes: int
    edges: int
    sources: int
    hops_max: int


class ColumnGraphOut(BaseModel):
    project: str
    object_id: str
    column_id: str
    has_lineage: bool
    nodes: list[GraphNodeOut]
    edges: list[GraphEdgeOut]
    totals: GraphTotalsOut
    stitching_enabled: bool = False
    stitched_projects: list[str] = []
    warnings: list[str] = []
