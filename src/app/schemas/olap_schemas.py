"""
Documented response contract of the OLAP endpoints (``contract_version`` 1).

The engine returns plain dictionaries for speed; these models describe them for
OpenAPI and are used by the test-suite to validate real responses, so the
documentation cannot drift from the implementation. Decimal measures are exact
decimal strings; ``null`` measures mean "no fact lines" (a missing combination),
which is different from an observed value of zero.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.olap.operations import Operation
from src.olap.state import OlapState


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── requests ─────────────────────────────────────────────────────────────────

class QueryRequest(_Strict):
    state: OlapState


class OperateRequest(_Strict):
    state: OlapState = Field(..., description="The state the operation applies to (the client's current state).")
    operation: Operation
    known_result_key: Optional[str] = Field(
        None, max_length=64,
        description="query_key of the result the client already holds; the result is omitted when unchanged.")


# ── response parts ───────────────────────────────────────────────────────────

class Measures(_Strict):
    revenue: Optional[str] = Field(None, description="SUM(total_revenue), exact decimal string; null = no lines.")
    quantity: Optional[str] = Field(None, description="SUM(quantity), exact decimal string; null = no lines.")
    invoices: Optional[int] = Field(None, description="COUNT(DISTINCT invoice_no) at this cell's grain.")
    lines: int = Field(..., description="Number of fact lines aggregated (0 = missing combination).")


class Member(_Strict):
    id: str = Field(..., description="Deterministic member ID: '<level>=<key>', 'country=~null', '~other', '~all'.")
    kind: Literal["member", "other", "all"]
    axis: str
    level: Optional[str]
    key: Optional[str]
    label: str
    index: int = Field(..., description="Position along the axis (display order).")
    rank: Optional[int] = None
    pinned: bool = False
    observed: bool = True
    ancestors: List[str] = Field(default_factory=list, description="Ancestor member IDs, outermost first.")
    parent_id: Optional[str] = None
    can_drill: bool = False
    unknown: bool = False
    description: Optional[str] = Field(None, description="Product description as loaded (never invented).")
    count: Optional[int] = Field(None, description="Other only: number of members aggregated.")


class TotalPosition(_Strict):
    id: str
    kind: Literal["all"]
    axis: str
    level: Literal["all"]
    key: None = None
    label: str
    index: int


class Axis(_Strict):
    axis: str
    title: str
    base_level: str
    levels: List[str]
    collapsed: bool
    top_n: int
    member_count: int
    visible_count: int
    other_count: int
    pinned_count: int
    members: List[Member]
    total: Optional[TotalPosition] = None


class Cell(Measures):
    id: str = Field(..., description="'time:<member id>|geo:<member id>|product:<member id>'.")
    kind: Literal["base", "subtotal", "grand_total"]
    coords: Dict[str, str]
    observed: bool


class Grid(_Strict):
    grouped_axes: List[str]
    shape: Dict[str, int]
    base_cells: int
    observed: int
    missing: int
    total_cells: int
    totals_included: bool


class Range(_Strict):
    min: Any
    max: Any
    count: int


class ValueRange(_Strict):
    measure: str
    base: Optional[Range]
    other: Optional[Range]
    subtotal: Optional[Range]


class TableHeader(_Strict):
    id: str
    label: str
    kind: str


class TableVerification(_Strict):
    against: str = Field(..., description="Independent source the table was compared with.")
    values_compared: int
    mismatches: int


class Table(_Strict):
    """2D table computed with conditional aggregation (SUM(CASE ...) per column, GROUPING SETS margins)."""

    kind: Literal["pivot", "slice", "dice"]
    measure: str
    row_axis: Optional[str]
    col_axis: Optional[str]
    description: Optional[str]
    source: str
    rows: List[TableHeader]
    cols: List[TableHeader]
    values: List[List[Optional[Measures]]]
    row_totals: List[Optional[Measures]]
    col_totals: List[Optional[Measures]]
    grand_total: Optional[Measures]
    verification: TableVerification


class CellsSum(_Strict):
    revenue: str
    quantity: str
    lines: int
    cells: int


class SelectionResult(_Strict):
    kind: Literal["slice", "dice"]
    label: Optional[str]
    members: Dict[str, List[str]]
    totals: Measures = Field(..., description="Independent SQL over the fact table with the slice/dice filter.")
    cube_totals: Measures
    cells_sum: CellsSum


class Check(_Strict):
    id: str
    label: str
    measure: Optional[str]
    values: Dict[str, Any]
    passed: bool
    detail: Optional[str]


class Integrity(_Strict):
    passed: bool
    checks: List[Check]
    scope: str


class SqlEntry(_Strict):
    purpose: str
    sql: Optional[str] = Field(None, description="Null when OLAP_EXPOSE_SQL is disabled.")
    params: Optional[Dict[str, Any]]
    fingerprint: str
    elapsed_ms: float
    rows: int
    cached: bool


class DatasetRef(_Strict):
    dataset_id: str
    version: int
    display_name: str


class View(_Strict):
    contract_version: Literal[1]
    dataset: DatasetRef
    query_key: str
    measure: str
    axes: Dict[str, Axis]
    grid: Grid
    cells: List[Cell]
    totals: Measures
    value_range: ValueRange
    table: Table
    selection: Optional[SelectionResult]
    integrity: Integrity
    notes: List[str]
    sql: List[SqlEntry]
    elapsed_ms: float
    served_from_cache: bool


class QueryResponse(_Strict):
    state: OlapState
    result_key: str
    result: View


class ReconcileRow(_Strict):
    parent_id: str
    parent_label: str
    children: int
    passed: bool
    revenue: Dict[str, Optional[str]]
    quantity: Dict[str, Optional[str]]
    invoices: Dict[str, int]


class Reconciliation(_Strict):
    axis: str
    parent_level: str
    child_level: str
    parents_checked: int
    mismatches: int
    passed: bool
    rows: List[ReconcileRow]
    invoice_note: str


class OperationResult(_Strict):
    op: str
    summary: str
    query_changed: bool
    before: Measures
    after: Measures
    reconciliation: Optional[Reconciliation]
    sql: List[SqlEntry]


class OperateResponse(_Strict):
    state: OlapState
    result_key: str
    result: Optional[View] = Field(None, description="Omitted (null) when result_key equals known_result_key.")
    operation: OperationResult
    elapsed_ms: float


class MetaResponse(_Strict):
    dataset: DatasetRef
    capabilities: Dict[str, Any]
    initial_state: OlapState
    limits: Dict[str, Any]


class CustomerOption(_Strict):
    key: Optional[str]
    label: str
    revenue: str
    invoices: int
    lines: int


class CustomerSearchResponse(_Strict):
    dataset_id: str
    customers: List[CustomerOption]


class KpiResponse(_Strict):
    dataset_id: str
    version: int
    lines: int
    invoices: int
    quantity: str
    revenue: str
