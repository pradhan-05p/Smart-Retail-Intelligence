"""
SQL compiler for the cube.

Every statement is assembled from fixed SQL fragments (``hierarchy.TIME_SQL`` and
the column names of the star schema). Values that come from requests - member
keys, customer IDs, Top-N limits, search text - are always bound as DuckDB named
parameters (``$name``); identifiers are never taken from input.

Conventions
-----------
* Members are mapped to integer *buckets* on the (small) dimension tables: the
  position of the member in the visible member list, or -1 for "Other". The fact
  table is then grouped by those integers, so a genuine NULL member (the Unknown
  country) can never be confused with a generated total.
* Totals are identified exclusively through ``GROUPING()`` flags.
* Measures: ``SUM(f.total_revenue)`` and ``SUM(f.quantity)`` are exact DECIMALs;
  invoices are ``COUNT(DISTINCT f.invoice_no)`` evaluated per grouping set (never
  summed across cells); ``COUNT(*)`` counts fact lines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.olap import hierarchy as H
from src.olap.state import OlapState

MEASURE_SQL = {
    "revenue": "SUM(f.total_revenue)",
    "quantity": "SUM(f.quantity)",
    "invoices": "COUNT(DISTINCT f.invoice_no)",
}
AGGREGATES = (
    "SUM(f.total_revenue) AS revenue,\n"
    "       SUM(f.quantity) AS quantity,\n"
    "       COUNT(DISTINCT f.invoice_no) AS invoices,\n"
    "       COUNT(*) AS lines"
)

# Per axis: dimension table, alias, surrogate key and natural member-key column.
DIMENSIONS = {
    "time": ("dim_date", "d", "date_key"),
    "geo": ("dim_geography", "g", "geography_key"),
    "product": ("dim_product", "p", "product_key"),
}


@dataclass
class Statement:
    purpose: str
    sql: str
    params: Dict[str, Any] = field(default_factory=dict)


class Params:
    """Named-parameter collector: ``bind`` returns the placeholder and records the value."""

    def __init__(self) -> None:
        self.values: Dict[str, Any] = {}

    def bind(self, name: str, value: Any, cast: Optional[str] = None) -> str:
        base, n = name, 2
        while name in self.values and self.values[name] != value:
            name = f"{base}_{n}"
            n += 1
        self.values[name] = value
        return f"${name}" + (f"::{cast}" if cast else "")


def _strip(sql: str) -> str:
    lines = [line.rstrip() for line in sql.strip("\n").splitlines()]
    indent = min((len(l) - len(l.lstrip()) for l in lines if l.strip()), default=0)
    return "\n".join(l[indent:] for l in lines if l.strip())


# ── member key expressions ───────────────────────────────────────────────────

def time_member_sql(state: OlapState, p: Params) -> str:
    """Member key of a dim_date row at the (possibly mixed) time level of the state."""
    base = state.levels.time
    by_level: Dict[str, List[str]] = {}
    for key in state.expanded.time:
        by_level.setdefault(H.time_level_of(key), []).append(key)
    branches = []
    for level in ("month", "quarter", "year"):  # deepest expansion wins
        keys = by_level.get(level)
        if keys:
            child = H.child_level("time", level)
            branches.append(f"WHEN list_contains({p.bind(f'expanded_{level}s', keys, 'VARCHAR[]')}, "
                            f"{H.TIME_SQL[level]}) THEN {H.TIME_SQL[child]}")
    if not branches:
        return H.TIME_SQL[base]
    return "CASE " + " ".join(branches) + f" ELSE {H.TIME_SQL[base]} END"


def member_key_sql(axis: str, state: OlapState, p: Params) -> str:
    if axis == "time":
        return time_member_sql(state, p)
    return "g.country" if axis == "geo" else "p.stock_code"


def scope_sql(state: OlapState, p: Params) -> Tuple[str, List[str]]:
    """Customer filter: (join clause, where conditions)."""
    if not state.customers:
        return "", []
    known = [c for c in state.customers if c is not None]
    parts = []
    if known:
        parts.append(f"list_contains({p.bind('customers', known, 'VARCHAR[]')}, c.customer_id)")
    if None in state.customers:
        parts.append("c.is_unknown")
    return "JOIN dim_customer c ON c.customer_key = f.customer_key", ["(" + " OR ".join(parts) + ")"]


def _where(conditions: Sequence[str]) -> str:
    return ("WHERE " + "\n  AND ".join(conditions)) if conditions else ""


def selection_conditions(state: OlapState, p: Params) -> Tuple[List[str], List[str]]:
    """Slice/dice filter on member keys: (dimension joins needed, conditions)."""
    joins, conds = [], []
    if state.selection is None:
        return joins, conds
    for axis in H.AXES:
        members = state.selection.members_on(axis)
        if not members:
            continue
        table, alias, sk = DIMENSIONS[axis]
        joins.append(f"JOIN {table} {alias} ON {alias}.{sk} = f.{sk}")
        keys = [m.key for m in members if m.key is not None]
        parts = []
        if keys:
            parts.append(f"list_contains({p.bind(f'selected_{axis}', keys, 'VARCHAR[]')}, {member_key_sql(axis, state, p)})")
        if any(m.key is None for m in members):
            parts.append("g.is_unknown")
        conds.append("(" + " OR ".join(parts) + ")")
    return joins, conds


# ── statements ───────────────────────────────────────────────────────────────

def ranking_statement(axis: str, state: OlapState, pinned: Sequence[Optional[str]]) -> Statement:
    """Members of one axis observed under the customer filter, ranked by the measure."""
    p = Params()
    table, alias, sk = DIMENSIONS[axis]
    key = member_key_sql(axis, state, p)
    extra = {"time": "", "geo": ", g.is_unknown", "product": ", p.product_description"}[axis]
    join, scope = scope_sql(state, p)
    known = [k for k in pinned if k is not None]
    pin = [f"list_contains({p.bind('pinned', known, 'VARCHAR[]')}, m.member_key)"]
    if axis == "geo" and None in pinned:
        pin.append("m.is_unknown")
    measure = MEASURE_SQL[state.measure]
    sql = f"""
        WITH m AS (
          SELECT {alias}.{sk}, {key} AS member_key{extra}
          FROM {table} {alias}
        )
        SELECT m.member_key{extra.replace(alias + '.', 'm.')},
               {AGGREGATES},
               ROW_NUMBER() OVER (ORDER BY {measure} DESC, m.member_key ASC NULLS LAST) AS member_rank,
               COUNT(*) OVER () AS member_count
        FROM fact_sales f
        JOIN m ON m.{sk} = f.{sk}
        {join}
        {_where(scope)}
        GROUP BY m.member_key{extra.replace(alias + '.', 'm.')}
        QUALIFY member_rank <= {p.bind('top_n', int(getattr(state.top_n, axis)), 'BIGINT')} OR {' OR '.join(pin)}
        ORDER BY member_rank
    """
    return Statement(f"members:{axis}", _strip(sql), p.values)


def _bucket_cte(axis: str, state: OlapState, p: Params, keys: Sequence[Optional[str]], unknown_bucket: int) -> str:
    table, alias, sk = DIMENSIONS[axis]
    name = f"{axis}_bucket"
    if axis == "geo":
        expr = (f"CASE WHEN g.is_unknown THEN {p.bind('geo_unknown_bucket', unknown_bucket, 'INTEGER')} "
                f"ELSE coalesce(list_position({p.bind('geo_members', list(keys), 'VARCHAR[]')}, g.country), 0) - 1 END")
    else:
        key = member_key_sql(axis, state, p)
        expr = f"coalesce(list_position({p.bind(f'{axis}_members', list(keys), 'VARCHAR[]')}, {key}), 0) - 1"
    return f"{name} AS (\n  SELECT {alias}.{sk}, {expr} AS bucket\n  FROM {table} {alias}\n)"


@dataclass
class AxisBuckets:
    axis: str
    keys: List[Optional[str]]       # bucket i -> member key (visible members, display order)
    unknown_bucket: int = -1        # geo only: bucket of the Unknown member, -1 if it is in Other


def grouped_statement(purpose: str, state: OlapState, axes: Sequence[AxisBuckets], grouping: str,
                      extra_joins: Sequence[str] = (), extra_conditions: Sequence[str] = (),
                      p: Optional[Params] = None) -> Statement:
    """Aggregate the fact table by member buckets of ``axes`` with the given GROUP BY clause."""
    p = p or Params()
    ctes = [_bucket_cte(b.axis, state, p, b.keys, b.unknown_bucket) for b in axes]
    cols = [f"{b.axis}_bucket.bucket AS bucket_{b.axis}" for b in axes]
    flags = [f"GROUPING({b.axis}_bucket.bucket) AS grouping_{b.axis}" for b in axes]
    joins = [f"JOIN {b.axis}_bucket ON {b.axis}_bucket.{DIMENSIONS[b.axis][2]} = f.{DIMENSIONS[b.axis][2]}" for b in axes]
    join, scope = scope_sql(state, p)
    select = ",\n       ".join(cols + flags + [AGGREGATES])
    sql = ("WITH " + ",\n".join(ctes) + "\n" if ctes else "") + (
        f"SELECT {select}\n"
        f"FROM fact_sales f\n" + "\n".join(joins + list(extra_joins) + ([join] if join else [])) + "\n"
        + (_where(list(extra_conditions) + scope) + "\n" if (extra_conditions or scope) else "")
        + grouping.replace("{cols}", ", ".join(f"{b.axis}_bucket.bucket" for b in axes))
    )
    return Statement(purpose, _strip(sql), p.values)


def cube_statement(state: OlapState, axes: Sequence[AxisBuckets]) -> Statement:
    """Every grouping set of the grouped axes: base cells, subtotals and the grand total."""
    grouping = "GROUP BY CUBE ({cols})" if axes else "GROUP BY GROUPING SETS (())"
    return grouped_statement("cube", state, axes, grouping)


def cross_tab_statement(purpose: str, state: OlapState, axes: Sequence[AxisBuckets]) -> Statement:
    """Cross-tab of up to two axes with margins under the active slice/dice filter."""
    p = Params()
    joins, conds = selection_conditions(state, p)
    names = [f"{b.axis}_bucket.bucket" for b in axes]
    if len(names) == 2:
        sets = f"({names[0]}, {names[1]}), ({names[0]}), ({names[1]}), ()"
    elif len(names) == 1:
        sets = f"({names[0]}), ()"
    else:
        sets = "()"
    # The selection joins use the plain dimension aliases (d, g, p); bucket CTEs have their own names.
    return grouped_statement(purpose, state, axes, f"GROUP BY GROUPING SETS ({sets})", joins, conds, p)


def pivot_statement(purpose: str, state: OlapState, row: Optional[AxisBuckets], col: Optional[AxisBuckets],
                    col_positions: Sequence[int], with_selection: bool) -> Statement:
    """2D pivot by conditional aggregation: one output column per visible column member.

    1. ``invoice_lines`` reduces the fact lines with
       ``GROUP BY GROUPING SETS ((row, col, invoice), (col, invoice))``: exact sums per invoice
       within each table cell, and per invoice within each column for the column-total row
       (``GROUPING(row) = 1``). An invoice spanning several rows is therefore counted once there.
    2. The outer query pivots with ``SUM(CASE WHEN col = k THEN … END)`` per column position.
       Each reduced row is unique per invoice within its group, so the per-column invoice count
       is a plain conditional ``COUNT``; only the row total needs ``COUNT(DISTINCT invoice_no)``
       because an invoice can span several columns.

    Bucket numbers are integers generated by the engine (never request input).
    """
    p = Params()
    joins, conds = selection_conditions(state, p) if with_selection else ([], [])
    axes = [b for b in (row, col) if b is not None]
    ctes = [_bucket_cte(b.axis, state, p, b.keys, b.unknown_bucket) for b in axes]
    bucket_joins = [f"JOIN {b.axis}_bucket ON {b.axis}_bucket.{DIMENSIONS[b.axis][2]} = f.{DIMENSIONS[b.axis][2]}"
                    for b in axes]
    rb = f"{row.axis}_bucket.bucket" if row is not None else None
    cb = f"{col.axis}_bucket.bucket" if col is not None else None
    detail = [k for k in (rb, cb) if k] + ["f.invoice_no"]
    margin = [k for k in (cb,) if k] + ["f.invoice_no"]
    if rb is not None:
        grouping = f"GROUP BY GROUPING SETS (({', '.join(detail)}), ({', '.join(margin)}))"
        keys = [f"{rb} AS rb", f"GROUPING({rb}) AS grouping_row"]
    else:
        grouping = "GROUP BY f.invoice_no"
        keys = []
    keys += ([f"{cb} AS cb"] if cb else []) + ["f.invoice_no AS invoice_no"]
    join, scope = scope_sql(state, p)
    where = conds + scope
    ctes.append(
        "invoice_lines AS (\n"
        "  SELECT " + ", ".join(keys) + ",\n"
        "         SUM(f.total_revenue) AS revenue, SUM(f.quantity) AS quantity, COUNT(*) AS lines\n"
        "  FROM fact_sales f\n"
        + "".join(f"  {j}\n" for j in bucket_joins + joins + ([join] if join else []))
        + (f"  {_where(where)}\n" if where else "")
        + f"  {grouping}\n)"
    )
    cols = ["rb AS bucket_row", "grouping_row"] if rb is not None else []
    for k, bucket in enumerate(col_positions if cb is not None else []):
        when = f"cb = {int(bucket)}"
        cols += [f"SUM(CASE WHEN {when} THEN revenue END) AS revenue_c{k}",
                 f"SUM(CASE WHEN {when} THEN quantity END) AS quantity_c{k}",
                 f"COUNT(CASE WHEN {when} THEN 1 END) AS invoices_c{k}",
                 f"COALESCE(SUM(CASE WHEN {when} THEN lines END), 0) AS lines_c{k}"]
    cols += ["SUM(revenue) AS revenue_all", "SUM(quantity) AS quantity_all",
             "COUNT(DISTINCT invoice_no) AS invoices_all", "COALESCE(SUM(lines), 0) AS lines_all"]
    sql = ("WITH " + ",\n".join(ctes) + "\n"
           "SELECT " + ",\n       ".join(cols) + "\n"
           "FROM invoice_lines\n"
           + ("GROUP BY grouping_row, rb" if rb is not None else ""))
    return Statement(purpose, _strip(sql), p.values)


def totals_statement(purpose: str, state: OlapState, with_selection: bool) -> Statement:
    """Grand totals straight from the fact table (customer filter, optionally slice/dice filter)."""
    p = Params()
    joins, conds = selection_conditions(state, p) if with_selection else ([], [])
    join, scope = scope_sql(state, p)
    sql = f"""
        SELECT {AGGREGATES}
        FROM fact_sales f
        {chr(10).join(joins + ([join] if join else []))}
        {_where(conds + scope)}
    """
    return Statement(purpose, _strip(sql), p.values)


def rollup_statement(state: OlapState) -> Statement:
    """Independent path to the grand total: GROUP BY ROLLUP over the calendar year."""
    p = Params()
    join, scope = scope_sql(state, p)
    sql = f"""
        SELECT d.year, GROUPING(d.year) AS grouping_year,
               {AGGREGATES}
        FROM fact_sales f
        JOIN dim_date d ON d.date_key = f.date_key
        {join}
        {_where(scope)}
        GROUP BY ROLLUP (d.year)
        ORDER BY grouping_year, d.year
    """
    return Statement("integrity:rollup", _strip(sql), p.values)


def _level_key_sql(axis: str, level: str) -> str:
    if level == "all":
        return "'~all'"
    if axis == "time":
        return H.TIME_SQL[level]
    return "g.country" if axis == "geo" else "p.stock_code"


def reconcile_statement(state: OlapState, axis: str, parent_level: str, child_level: str,
                        parent_keys: Optional[Sequence[str]]) -> Statement:
    """Parent aggregates next to the sum of their children's aggregates (both computed in SQL)."""
    p = Params()
    table, alias, sk = DIMENSIONS[axis]
    parent = _level_key_sql(axis, parent_level)
    child = _level_key_sql(axis, child_level)
    join, scope = scope_sql(state, p)
    conds = list(scope)
    if parent_keys:
        conds.append(f"list_contains({p.bind('parents', list(parent_keys), 'VARCHAR[]')}, {parent})")
    sql = f"""
        WITH facts AS (
          SELECT {parent} AS parent_key, {child} AS child_key, f.total_revenue, f.quantity, f.invoice_no
          FROM fact_sales f
          JOIN {table} {alias} ON {alias}.{sk} = f.{sk}
          {join}
          {_where(conds)}
        ),
        children AS (
          SELECT parent_key, child_key, SUM(total_revenue) AS revenue, SUM(quantity) AS quantity,
                 COUNT(DISTINCT invoice_no) AS invoices
          FROM facts GROUP BY parent_key, child_key
        ),
        parents AS (
          SELECT parent_key, SUM(total_revenue) AS revenue, SUM(quantity) AS quantity,
                 COUNT(DISTINCT invoice_no) AS invoices
          FROM facts GROUP BY parent_key
        )
        SELECT pa.parent_key,
               pa.revenue AS parent_revenue, SUM(ch.revenue) AS children_revenue,
               pa.quantity AS parent_quantity, SUM(ch.quantity) AS children_quantity,
               pa.invoices AS parent_invoices, SUM(ch.invoices) AS children_invoices_sum,
               COUNT(*) AS children
        FROM parents pa
        JOIN children ch ON ch.parent_key IS NOT DISTINCT FROM pa.parent_key
        GROUP BY pa.parent_key, pa.revenue, pa.quantity, pa.invoices
        ORDER BY pa.parent_key NULLS LAST
    """
    return Statement(f"reconcile:{axis}", _strip(sql), p.values)


def existence_statement(axis: str, level: str, keys: Sequence[str]) -> Statement:
    """Which of the given member keys exist in the dataset (ignoring the customer filter)."""
    p = Params()
    bound = p.bind("keys", list(keys), "VARCHAR[]")
    if axis == "time":
        sql = f"SELECT DISTINCT {H.TIME_SQL[level]} AS member_key FROM dim_date d " \
              f"WHERE d.has_sales AND list_contains({bound}, {H.TIME_SQL[level]})"
    elif axis == "geo":
        sql = f"SELECT country AS member_key FROM dim_geography WHERE NOT is_unknown AND list_contains({bound}, country)"
    elif axis == "product":
        sql = f"SELECT stock_code AS member_key, product_description FROM dim_product " \
              f"WHERE list_contains({bound}, stock_code)"
    else:  # customer
        sql = f"SELECT customer_id AS member_key FROM dim_customer WHERE NOT is_unknown AND list_contains({bound}, customer_id)"
    return Statement(f"validate:{axis}", sql, p.values)


CAPABILITIES_SQL = _strip("""
    SELECT
      (SELECT count(*) FROM fact_sales) AS lines,
      (SELECT count(*) FROM dim_geography WHERE NOT is_unknown) AS countries,
      (SELECT count(*) FROM fact_sales f JOIN dim_geography g USING (geography_key) WHERE g.is_unknown) AS unknown_country_lines,
      (SELECT count(*) FROM dim_product) AS products,
      (SELECT count(*) FROM dim_product WHERE product_description IS NOT NULL) AS described_products,
      (SELECT count(*) FROM dim_customer WHERE NOT is_unknown) AS customers,
      (SELECT count(*) FROM fact_sales f JOIN dim_customer c USING (customer_key) WHERE c.is_unknown) AS unknown_customer_lines,
      (SELECT min(full_date) FROM dim_date WHERE has_sales) AS date_from,
      (SELECT max(full_date) FROM dim_date WHERE has_sales) AS date_to,
      (SELECT count(DISTINCT year) FROM dim_date WHERE has_sales) AS years,
      (SELECT count(DISTINCT year_quarter) FROM dim_date WHERE has_sales) AS quarters,
      (SELECT count(DISTINCT year_month) FROM dim_date WHERE has_sales) AS months,
      (SELECT count(*) FROM dim_date WHERE has_sales) AS days,
      (SELECT count(*) FROM fact_sales WHERE is_cancellation) AS cancellation_lines,
      (SELECT SUM(total_revenue) FROM fact_sales WHERE is_cancellation) AS cancellation_revenue,
      (SELECT count(*) FROM fact_sales WHERE total_revenue < 0) AS negative_revenue_lines
""")


def capabilities_statement() -> Statement:
    return Statement("capabilities", CAPABILITIES_SQL, {})


def customer_search_statement(query: str, limit: int) -> Statement:
    p = Params()
    q = p.bind("q", query.lower(), "VARCHAR")
    sql = f"""
        SELECT c.customer_id, c.is_unknown,
               SUM(f.total_revenue) AS revenue, COUNT(DISTINCT f.invoice_no) AS invoices, COUNT(*) AS lines
        FROM fact_sales f
        JOIN dim_customer c ON c.customer_key = f.customer_key
        WHERE {q} = ''
           OR contains(lower(coalesce(c.customer_id, '')), {q})
           OR (c.is_unknown AND contains('unknown customer', {q}))
        GROUP BY c.customer_id, c.is_unknown
        ORDER BY revenue DESC, c.customer_id NULLS LAST
        LIMIT {int(limit)}
    """
    return Statement("customers:search", _strip(sql), p.values)
