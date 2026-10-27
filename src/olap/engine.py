"""
OLAP query engine: executes the compiled SQL against the selected dataset's
read-only DuckDB warehouse and assembles the documented view contract.

Flow for one state
------------------
1. resolve the dataset (registry) and its published, immutable warehouse version;
2. validate every member the state references against the dataset;
3. discover the visible members per axis (top-N by the measure, plus pinned
   members), the rest forming an "Other" bucket;
4. run one ``GROUP BY CUBE`` over member buckets: base cells, every subtotal and
   the grand total, identified by ``GROUPING()`` flags;
5. build the 2D table (pivot / slice plane from the CUBE rows, dice from its own
   filtered GROUPING SETS query), the selection totals (independent SQL) and the
   integrity checks (base table, ROLLUP, grouping sets, displayed cells);
6. return cells with deterministic IDs, axis metadata, totals, diagnostics.

Nothing is fabricated: an empty selection yields empty cells, missing combinations
are reported as missing (``observed: false``, measures ``null``), and every number
comes from SQL over the dataset. Monetary values stay ``Decimal`` end to end and are
serialised as exact decimal strings.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations, product as cartesian
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import duckdb

from src.config import settings
from src.ingestion.errors import DatasetNotReady, DatasetNotSelected
from src.olap import hierarchy as H
from src.olap import sql as Q
from src.olap.errors import CapabilityUnavailable, CubeTooLarge, MemberNotVisible, UnknownMember
from src.olap.operations import CellInfo, MemberInfo, Transition, ViewIndex
from src.olap.state import CellFocus, MemberRef, OlapState, TopN, initial_levels

logger = logging.getLogger("sri.olap")

CONTRACT_VERSION = 1


# ── values ───────────────────────────────────────────────────────────────────

def dec_str(value: Any) -> Optional[str]:
    """Exact decimal string (keeps the warehouse scale); never via float."""
    if value is None:
        return None
    d = Decimal(value)
    if d == 0:
        d = abs(d)
    return format(d, "f")


def qty_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = dec_str(value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def measures_of(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if row is None:
        return {"revenue": None, "quantity": None, "invoices": None, "lines": 0}
    return {
        "revenue": dec_str(row["revenue"] if row["revenue"] is not None else Decimal(0)),
        "quantity": qty_str(row["quantity"] if row["quantity"] is not None else Decimal(0)),
        "invoices": int(row["invoices"] or 0),
        "lines": int(row["lines"] or 0),
    }


ZERO_MEASURES = {"revenue": "0", "quantity": "0", "invoices": 0, "lines": 0}


def _num(value: Any) -> Decimal:
    return Decimal(value) if value is not None else Decimal(0)


# ── caches (warehouse versions are immutable, so results never go stale) ─────

class _LRU:
    def __init__(self, budget: int, weigh=lambda v: 1) -> None:
        self.budget = budget
        self.weigh = weigh
        self.used = 0
        self.data: "OrderedDict[Any, Any]" = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            if key not in self.data:
                return None
            self.data.move_to_end(key)
            return self.data[key]

    def put(self, key, value) -> None:
        weight = self.weigh(value)
        if weight > self.budget:
            return
        with self.lock:
            if key in self.data:
                self.used -= self.weigh(self.data.pop(key))
            self.data[key] = value
            self.used += weight
            while self.used > self.budget and self.data:
                _, old = self.data.popitem(last=False)
                self.used -= self.weigh(old)

    def clear(self) -> None:
        with self.lock:
            self.data.clear()
            self.used = 0


@dataclass
class _Result:
    columns: List[str]
    rows: List[tuple]
    elapsed_ms: float

    def dicts(self) -> List[Dict[str, Any]]:
        return [dict(zip(self.columns, row)) for row in self.rows]


STATEMENT_CACHE = _LRU(settings.OLAP_CACHE_ROWS, weigh=lambda r: max(1, len(r.rows)))
VIEW_CACHE = _LRU(12)


def clear_caches() -> None:
    STATEMENT_CACHE.clear()
    VIEW_CACHE.clear()


# ── dataset context & execution ──────────────────────────────────────────────

@dataclass
class DatasetContext:
    dataset_id: str
    version: int
    path: Path
    display_name: str
    mapped_roles: List[str]


def resolve_context(dataset_id: Optional[str]) -> DatasetContext:
    from src.ingestion.service import get_ingestion_service

    if not dataset_id or dataset_id in ("active", "default"):
        raise DatasetNotSelected("No dataset selected. Upload a CSV or choose a loaded dataset, then pass its dataset_id.")
    ready = get_ingestion_service().resolve_ready(dataset_id)
    return DatasetContext(ready.dataset_id, ready.version, ready.path, ready.display_name, list(ready.mapped_roles))


def _safe_params(params: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for name, value in params.items():
        if isinstance(value, list):
            shown = [v if v is None or not isinstance(v, str) else v[:80] for v in value[:20]]
            out[name] = shown + ([f"... {len(value) - 20} more"] if len(value) > 20 else [])
        elif isinstance(value, str):
            out[name] = value[:80]
        else:
            out[name] = value
    return out


class Executor:
    """Runs statements on one dataset version; opens the warehouse lazily (cache hits need no connection)."""

    def __init__(self, ctx: DatasetContext) -> None:
        self.ctx = ctx
        self.con: Optional[duckdb.DuckDBPyConnection] = None
        self.log: List[Dict[str, Any]] = []

    def __enter__(self) -> "Executor":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        if self.con is not None:
            self.con.close()
            self.con = None

    def _connect(self) -> duckdb.DuckDBPyConnection:
        if self.con is None:
            try:
                con = duckdb.connect(str(self.ctx.path), read_only=True)
            except duckdb.Error as exc:
                raise DatasetNotReady("The dataset's warehouse could not be opened; reload the dataset.") from exc
            meta = dict(con.execute("SELECT key, value FROM meta_dataset").fetchall())
            if meta.get("dataset_id") != self.ctx.dataset_id or meta.get("version") != str(self.ctx.version):
                con.close()
                raise DatasetNotReady("The warehouse file does not belong to this dataset version.")
            self.con = con
        return self.con

    def run(self, stmt: Q.Statement) -> List[Dict[str, Any]]:
        key = (self.ctx.dataset_id, self.ctx.version, stmt.sql, json.dumps(stmt.params, sort_keys=True, default=str))
        hit = STATEMENT_CACHE.get(key)
        cached = hit is not None
        if hit is None:
            con = self._connect()
            t0 = time.perf_counter()
            cur = con.execute(stmt.sql, stmt.params)
            rows = cur.fetchall()
            columns = [d[0] for d in cur.description]
            hit = _Result(columns, rows, round((time.perf_counter() - t0) * 1000, 2))
            STATEMENT_CACHE.put(key, hit)
        self.log.append({
            "purpose": stmt.purpose,
            "sql": stmt.sql if settings.OLAP_EXPOSE_SQL else None,
            "params": _safe_params(stmt.params) if settings.OLAP_EXPOSE_SQL else None,
            "fingerprint": hashlib.sha256(stmt.sql.encode()).hexdigest()[:16],
            "elapsed_ms": hit.elapsed_ms,
            "rows": len(hit.rows),
            "cached": cached,
        })
        return hit.dicts()


# ── capabilities & initial state ─────────────────────────────────────────────

def capabilities(ctx: DatasetContext, ex: Executor) -> Dict[str, Any]:
    row = ex.run(Q.capabilities_statement())[0]
    mapped = set(ctx.mapped_roles)
    lines = int(row["lines"])
    counts = {"year": int(row["years"]), "quarter": int(row["quarters"]), "month": int(row["months"]), "day": int(row["days"])}
    default_level = next((lv for lv in ("year", "quarter", "month", "day") if counts[lv] >= 2), "year")

    def reason(role: str, available: bool, what: str, empty: str) -> Optional[str]:
        if available:
            return None
        if role not in mapped:
            return f"No {what} column was mapped when this dataset was loaded. {empty}"
        return f"The {what} column is empty for every loaded line. {empty}"

    geo_ok = int(row["countries"]) > 0
    cust_ok = int(row["customers"]) > 0
    return {
        "empty": lines == 0,
        "lines": lines,
        "time": {
            "available": lines > 0,
            "levels": counts,
            "date_from": str(row["date_from"]) if row["date_from"] else None,
            "date_to": str(row["date_to"]) if row["date_to"] else None,
            "default_level": default_level,
            "reason": None if lines else "The dataset has no loaded lines.",
        },
        "geo": {
            "available": geo_ok,
            "members": int(row["countries"]),
            "unknown_lines": int(row["unknown_country_lines"]),
            "reason": reason("country", geo_ok, "country",
                             "Geography is shown as a single All member; drilling, slicing and dicing by country "
                             "are not available."),
        },
        "product": {
            "available": int(row["products"]) > 0,
            "members": int(row["products"]),
            "descriptions": int(row["described_products"]) > 0,
            "reason": None if int(row["described_products"]) else
            "No product descriptions were loaded; products are labelled by stock code only.",
        },
        "customer": {
            "available": cust_ok,
            "members": int(row["customers"]),
            "unknown_lines": int(row["unknown_customer_lines"]),
            "reason": reason("customer_id", cust_ok, "customer ID",
                             "The customer filter is not available."),
        },
        "cancellations": {
            "lines": int(row["cancellation_lines"]),
            "revenue": dec_str(row["cancellation_revenue"]) if row["cancellation_revenue"] is not None else "0",
            "negative_revenue_lines": int(row["negative_revenue_lines"]),
        },
    }


def initial_state(ctx: DatasetContext, caps: Dict[str, Any]) -> OlapState:
    cap = settings.OLAP_MAX_TOP_N
    return OlapState(dataset_id=ctx.dataset_id, levels=initial_levels(caps),
                     top_n=TopN(time=min(12, cap), geo=min(8, cap), product=min(8, cap)))


def limits() -> Dict[str, Any]:
    return {"max_top_n": settings.OLAP_MAX_TOP_N, "max_cells": settings.OLAP_MAX_CELLS,
            "sql_exposed": settings.OLAP_EXPOSE_SQL}


# ── member validation & discovery ────────────────────────────────────────────

def _referenced(state: OlapState) -> Dict[str, Dict[str, set]]:
    """Member keys referenced by the state, per axis and level (customers under 'customer')."""
    refs: Dict[str, Dict[str, set]] = {"time": {}, "geo": {}, "product": {}, "customer": {}}
    for key in state.expanded.time:
        refs["time"].setdefault(H.time_level_of(key), set()).add(key)
    if state.selection is not None:
        for axis in H.AXES:
            for m in state.selection.members_on(axis):
                refs[axis].setdefault(m.level, set()).add(m.key)
    if state.customers:
        refs["customer"]["customer"] = set(state.customers)
    return refs


def validate_references(state: OlapState, ex: Executor, caps: Dict[str, Any]) -> Dict[str, Dict[Optional[str], Dict]]:
    """Every referenced member must exist in the dataset. Returns product descriptions of selected products."""
    found: Dict[str, Dict[Optional[str], Dict]] = {"product": {}}
    for axis, by_level in _referenced(state).items():
        for level, keys in by_level.items():
            known = sorted(k for k in keys if k is not None)
            present = set()
            if known:
                rows = ex.run(Q.existence_statement(axis, level, known))
                present = {r["member_key"] for r in rows}
                if axis == "product":
                    found["product"].update({r["member_key"]: r for r in rows})
            missing = [k for k in known if k not in present]
            if None in keys:
                unknown_lines = caps["geo"]["unknown_lines"] if axis == "geo" else caps["customer"]["unknown_lines"]
                if not unknown_lines:
                    missing.append("Unknown")
            if missing:
                what = "customer" if axis == "customer" else f"{H.LEVEL_TITLES.get(level, level).lower()}"
                shown = [repr(m if len(m) <= 40 else m[:37] + "...") for m in missing[:5]]
                raise UnknownMember(
                    f"The dataset has no {what} {', '.join(shown)}"
                    + (f" (and {len(missing) - 5} more)" if len(missing) > 5 else "") + ".",
                    hint="Members must exist in the selected dataset; reset the cube after switching datasets.",
                )
    return found


@dataclass
class AxisView:
    axis: str
    collapsed: bool
    base_level: str
    members: List[Dict[str, Any]]                  # visible members in display order
    other: Optional[Dict[str, Any]]
    member_count: int
    pinned_count: int
    top_n: int
    buckets: Optional[Q.AxisBuckets] = None
    total: Optional[Dict[str, Any]] = None

    @property
    def positions(self) -> List[int]:
        """Bucket indices of the base grid along this axis (visible members, then Other = -1)."""
        return list(range(len(self.members))) + ([-1] if self.other else [])

    def member_id_at(self, bucket: Optional[int]) -> str:
        if bucket is None:
            return H.ALL_ID
        if bucket == -1:
            return H.OTHER_ID
        return self.members[bucket]["id"]

    def bucket_of(self, mid: str) -> Optional[int]:
        if mid == H.OTHER_ID:
            return -1 if self.other else None
        for i, m in enumerate(self.members):
            if m["id"] == mid:
                return i
        return None


def _member_entry(axis: str, key: Optional[str], level: str, rank: Optional[int], pinned: bool,
                  observed: bool, description: Optional[str]) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "id": H.member_id(level, key), "kind": "member", "axis": axis, "level": level, "key": key,
        "rank": rank, "pinned": pinned, "observed": observed,
    }
    if axis == "time":
        ancestors = [H.member_id(H.time_level_of(a), a) for a in H.time_ancestors(key)]
        entry.update(label=H.time_label(key), ancestors=ancestors, parent_id=ancestors[-1] if ancestors else H.ALL_ID,
                     can_drill=level != "day", unknown=False, description=None)
    elif axis == "geo":
        entry.update(label="Unknown country" if key is None else key, ancestors=[], parent_id=H.ALL_ID,
                     can_drill=False, unknown=key is None, description=None)
    else:
        entry.update(label=key, ancestors=[], parent_id=H.ALL_ID, can_drill=False, unknown=False,
                     description=description)
    return entry


def discover_axis(axis: str, state: OlapState, ex: Executor, known: Dict[str, Dict]) -> AxisView:
    title = H.AXIS_TITLES[axis]
    n = int(getattr(state.top_n, axis))
    if state.collapsed(axis):
        all_member = {"id": H.ALL_ID, "kind": "all", "axis": axis, "level": "all", "key": None,
                      "label": f"All {title.lower()}", "index": 0, "ancestors": [], "parent_id": None,
                      "can_drill": True, "unknown": False, "description": None, "pinned": False, "observed": True,
                      "rank": None}
        return AxisView(axis, True, "all", [all_member], None, 1, 0, n)

    pinned = state.pinned_keys(axis)
    selected = {m.key for m in state.selection.members_on(axis)} if state.selection is not None else set()
    rows = ex.run(Q.ranking_statement(axis, state, pinned))
    member_count = int(rows[0]["member_count"]) if rows else 0

    def is_pinned(row) -> bool:
        if axis == "geo" and row.get("is_unknown"):
            return None in pinned
        return row["member_key"] in pinned

    pinned_rows = [r for r in rows if is_pinned(r)]
    free_rows = [r for r in rows if not is_pinned(r)]
    chosen = pinned_rows + free_rows[: max(n - len(pinned_rows), 0)]

    def key_of(row) -> Optional[str]:
        return None if (axis == "geo" and row.get("is_unknown")) else row["member_key"]

    entries = []
    for r in chosen:
        key = key_of(r)
        level = H.time_level_of(key) if axis == "time" else getattr(state.levels, axis)
        entries.append(_member_entry(axis, key, level, int(r["member_rank"]), is_pinned(r), True,
                                     r.get("product_description")))
    observed_keys = {key_of(r) for r in rows}
    for key in sorted((k for k in selected if k not in observed_keys), key=lambda k: (k is None, k or "")):
        level = H.time_level_of(key) if axis == "time" else getattr(state.levels, axis)
        desc = known.get("product", {}).get(key, {}).get("product_description") if axis == "product" else None
        entries.append(_member_entry(axis, key, level, None, True, False, desc))
        member_count += 1

    if axis == "time":
        entries.sort(key=lambda e: H.time_sort_key(e["key"]))
    else:
        entries.sort(key=lambda e: (e["rank"] is None, e["rank"] or 0, e["key"] or ""))
    for i, e in enumerate(entries):
        e["index"] = i

    other_count = member_count - len(entries)
    other = None
    if other_count > 0:
        other = {"id": H.OTHER_ID, "kind": "other", "axis": axis, "level": None, "key": None,
                 "label": f"Other ({other_count:,})", "count": other_count, "index": len(entries),
                 "ancestors": [], "parent_id": H.ALL_ID, "can_drill": False, "unknown": False,
                 "description": None, "pinned": False, "observed": True, "rank": None}
    keys = [e["key"] for e in entries]
    unknown_bucket = next((i for i, e in enumerate(entries) if e["unknown"]), -1)
    view = AxisView(axis, False, getattr(state.levels, axis), entries, other, member_count,
                    sum(1 for e in entries if e["pinned"]), n,
                    Q.AxisBuckets(axis, keys, unknown_bucket))
    if state.show_totals:
        view.total = {"id": H.ALL_ID, "kind": "all", "axis": axis, "level": "all", "key": None,
                      "label": f"All {title.lower()}", "index": len(entries) + (1 if other else 0)}
    return view


# ── view assembly ────────────────────────────────────────────────────────────

def _axis_json(view: AxisView) -> Dict[str, Any]:
    levels = sorted({m["level"] for m in view.members if m["kind"] == "member"},
                    key=lambda lv: H.level_index(view.axis, lv)) if not view.collapsed else ["all"]
    return {
        "axis": view.axis,
        "title": H.AXIS_TITLES[view.axis],
        "base_level": view.base_level,
        "levels": levels,
        "collapsed": view.collapsed,
        "top_n": view.top_n,
        "member_count": view.member_count,
        "visible_count": len(view.members) if not view.collapsed else 1,
        "other_count": view.other["count"] if view.other else 0,
        "pinned_count": view.pinned_count,
        "members": view.members + ([view.other] if view.other else []),
        "total": view.total,
    }


def _subsets(axes: Sequence[str]) -> List[Tuple[str, ...]]:
    out: List[Tuple[str, ...]] = []
    for r in range(1, len(axes) + 1):
        out.extend(combinations(axes, r))
    return out


def _value(m: Dict[str, Any], measure: str) -> Optional[Decimal]:
    v = m.get(measure)
    return None if v is None else Decimal(str(v))


def _range(values: Iterable[Optional[Decimal]], measure: str) -> Optional[Dict[str, Any]]:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    fmt = (lambda d: int(d)) if measure == "invoices" else (dec_str if measure == "revenue" else qty_str)
    return {"min": fmt(min(vals)), "max": fmt(max(vals)), "count": len(vals)}


def _check(cid: str, label: str, values: Dict[str, Any], passed: bool, detail: Optional[str] = None,
           measure: Optional[str] = None) -> Dict[str, Any]:
    return {"id": cid, "label": label, "measure": measure, "values": values, "passed": bool(passed), "detail": detail}


def _all_equal(values: Sequence[Any]) -> bool:
    return all(v == values[0] for v in values[1:])


def build_view(ctx: DatasetContext, state: OlapState, ex: Executor, caps: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.perf_counter()
    log_start = len(ex.log)
    if state.dataset_id != ctx.dataset_id:
        raise DatasetNotSelected("The state belongs to a different dataset.")
    if not state.collapsed("geo") and not caps["geo"]["available"]:
        raise CapabilityUnavailable(caps["geo"]["reason"] or "Geography is not available for this dataset.")
    if state.customers and not caps["customer"]["available"] and any(c is not None for c in state.customers):
        raise CapabilityUnavailable(caps["customer"]["reason"] or "The customer filter is not available.")
    known = validate_references(state, ex, caps)

    axes = {axis: discover_axis(axis, state, ex, known) for axis in H.AXES}
    grouped = [a for a in H.AXES if not axes[a].collapsed]
    grid_size = 1
    for a in grouped:
        grid_size *= len(axes[a].positions)
    if grid_size > settings.OLAP_MAX_CELLS:
        raise CubeTooLarge(f"The visible cube would have {grid_size:,} base cells (limit {settings.OLAP_MAX_CELLS:,}).",
                           hint="Lower Top-N on one of the axes or roll an axis up.")

    rows = ex.run(Q.cube_statement(state, [axes[a].buckets for a in grouped]))
    lookup: Dict[Tuple, Dict[str, Any]] = {}
    for r in rows:
        if not r["lines"]:
            continue  # an empty grouping set (no fact lines in scope) is not an observation
        # GROUPING() is authoritative for totals; a NULL bucket alone never marks a total.
        coord = tuple(None if int(r[f"grouping_{a}"]) == 1 else int(r[f"bucket_{a}"]) for a in grouped)
        lookup[coord] = r

    def coords_for(combo: Dict[str, Optional[int]]) -> Dict[str, str]:
        return {a: (H.ALL_ID if axes[a].collapsed else axes[a].member_id_at(combo[a])) for a in H.AXES}

    def make_cell(kind: str, combo: Dict[str, Optional[int]]) -> Dict[str, Any]:
        row = lookup.get(tuple(combo[a] for a in grouped))
        coords = coords_for(combo)
        cell = {"id": H.cell_id(coords), "kind": kind, "coords": coords, "observed": row is not None}
        cell.update(measures_of(row))
        return cell

    base_cells: List[Dict[str, Any]] = []
    for combo in cartesian(*[axes[a].positions for a in grouped]):  # one empty combo if every axis is collapsed
        base_cells.append(make_cell("base", dict(zip(grouped, combo))))

    total_cells: List[Dict[str, Any]] = []
    for subset in _subsets(grouped):
        rest = [a for a in grouped if a not in subset]
        kind = "grand_total" if len(rest) == 0 else "subtotal"
        for combo in cartesian(*[axes[a].positions for a in rest]):
            c = dict(zip(rest, combo))
            c.update({a: None for a in subset})
            total_cells.append(make_cell(kind, c))
    grand_row = lookup.get(tuple(None for _ in grouped)) if grouped else lookup.get(())
    totals = measures_of(grand_row) if grand_row is not None else dict(ZERO_MEASURES)

    measure = state.measure
    ranges = {
        "measure": measure,
        "base": _range((_value(c, measure) for c in base_cells if c["observed"] and H.OTHER_ID not in c["coords"].values()), measure),
        "other": _range((_value(c, measure) for c in base_cells if c["observed"] and H.OTHER_ID in c["coords"].values()), measure),
        "subtotal": _range((_value(c, measure) for c in total_cells if c["observed"] and c["kind"] == "subtotal"), measure),
    }

    table, selection = _table_and_selection(state, axes, grouped, lookup, base_cells, ex)
    integrity = _integrity(state, ex, grand_row, base_cells, total_cells, grouped, selection, table)

    cells = base_cells + (total_cells if state.show_totals else [])
    observed = sum(1 for c in base_cells if c["observed"])
    notes = _notes(state, axes, caps)
    return {
        "contract_version": CONTRACT_VERSION,
        "dataset": {"dataset_id": ctx.dataset_id, "version": ctx.version, "display_name": ctx.display_name},
        "query_key": state.query_key(),
        "measure": measure,
        "axes": {a: _axis_json(axes[a]) for a in H.AXES},
        "grid": {"grouped_axes": grouped, "shape": {a: len(axes[a].positions) if a in grouped else 1 for a in H.AXES},
                 "base_cells": len(base_cells), "observed": observed, "missing": len(base_cells) - observed,
                 "total_cells": len(total_cells), "totals_included": state.show_totals},
        "cells": cells,
        "totals": totals,
        "value_range": ranges,
        "table": table,
        "selection": selection,
        "integrity": integrity,
        "notes": notes,
        "sql": list(ex.log[log_start:]),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
    }


def _notes(state: OlapState, axes: Dict[str, AxisView], caps: Dict[str, Any]) -> List[str]:
    notes = []
    for a in H.AXES:
        v = axes[a]
        if v.other:
            notes.append(f"{H.AXIS_TITLES[a]}: showing {len(v.members)} of {v.member_count:,} members "
                         f"(top {v.top_n} by {state.measure}" + (f", {v.pinned_count} pinned" if v.pinned_count else "")
                         + f"); the other {v.other['count']:,} are aggregated in 'Other'.")
    if state.customers:
        notes.append(f"Customer filter: {len(state.customers)} customer(s). Every number, including the integrity "
                     "checks, is computed under this filter.")
    canc = caps["cancellations"]
    if canc["lines"]:
        notes.append(f"{canc['lines']:,} cancellation lines are loaded (revenue {canc['revenue']}); "
                     "revenue and quantity are net of them.")
    for axis in ("geo", "customer"):
        if caps[axis]["reason"]:
            notes.append(caps[axis]["reason"])
    if not caps["product"]["descriptions"]:
        notes.append(caps["product"]["reason"])
    return notes


def _members_for_table(axis: AxisView, keep: Optional[set] = None) -> List[Tuple[int, Dict[str, Any]]]:
    out = [(i, m) for i, m in enumerate(axis.members) if keep is None or m["id"] in keep]
    if axis.other and keep is None:
        out.append((-1, axis.other))
    return out


def _pivot_measures(row: Optional[Dict[str, Any]], suffix: str) -> Optional[Dict[str, Any]]:
    """Measures of one pivot output column (None when the column has no lines in that row)."""
    if row is None or not row[f"lines_{suffix}"]:
        return None
    return {"revenue": dec_str(_num(row[f"revenue_{suffix}"])), "quantity": qty_str(_num(row[f"quantity_{suffix}"])),
            "invoices": int(row[f"invoices_{suffix}"] or 0), "lines": int(row[f"lines_{suffix}"])}


def _table_and_selection(state: OlapState, axes: Dict[str, AxisView], grouped: List[str], lookup: Dict,
                         base_cells: List[Dict], ex: Executor):
    """The 2D table of the view, computed with conditional aggregation and verified against grouping sets.

    pivot: rows = first grouped axis in axis_order, columns = second, the third aggregated;
    slice: the plane of the two other axes under the slice filter;
    dice:  the first two grouped axes under the dice filter (only the selected members).
    """
    sel = state.selection
    exclude = {sel.axis} if sel is not None and sel.kind == "slice" else set()
    tax = [a for a in state.axis_order if a in grouped and a not in exclude][:2]
    row_axis = tax[0] if tax else None
    col_axis = tax[1] if len(tax) > 1 else None

    if sel is None:
        kind = "pivot"
        keep: Dict[str, Optional[set]] = {a: None for a in H.AXES}
        fixed: Dict[str, Optional[int]] = {}
        reference = lambda combo: lookup.get(tuple(combo.get(a) for a in grouped))  # noqa: E731
        source = "conditional aggregation (SUM(CASE ...) per column, GROUPING SETS for the column totals)"
        others = [a for a in grouped if a not in tax]
        description = ("All " + ", ".join(H.AXIS_TITLES[a].lower() for a in others)) if others else None
    elif sel.kind == "slice":
        kind = "slice"
        keep = {a: None for a in H.AXES}
        sb = axes[sel.axis].bucket_of(sel.member.id)
        fixed = {sel.axis: sb}
        reference = lambda combo: lookup.get(tuple(combo.get(a) for a in grouped))  # noqa: E731
        source = f"conditional aggregation with {sel.axis} = the sliced member"
        description = f"{H.AXIS_TITLES[sel.axis]} = {axes[sel.axis].members[sb]['label']}"
    else:
        kind = "dice"
        keep = {a: ({m.id for m in sel.members_on(a)} or None) for a in H.AXES}
        fixed = {}
        drows = ex.run(Q.cross_tab_statement("dice:grouping_sets", state, [axes[a].buckets for a in tax]))
        dlookup = {tuple(None if int(r[f"grouping_{a}"]) == 1 else int(r[f"bucket_{a}"]) for a in tax): r
                   for r in drows if r["lines"]}
        reference = lambda combo: dlookup.get(tuple(combo.get(a) for a in tax))  # noqa: E731
        source = "conditional aggregation under the dice filter"
        description = " x ".join(f"{H.AXIS_TITLES[a]} ({len(sel.members_on(a))})" for a in H.AXES if sel.members_on(a))

    rows_m = _members_for_table(axes[row_axis], keep[row_axis]) if row_axis else []
    cols_m = _members_for_table(axes[col_axis], keep[col_axis]) if col_axis else []
    col_positions = [b for b, _ in cols_m]
    prows = ex.run(Q.pivot_statement(f"table:{kind}", state, axes[row_axis].buckets if row_axis else None,
                                     axes[col_axis].buckets if col_axis else None, col_positions, sel is not None))
    by_row: Dict[Optional[int], Dict[str, Any]] = {}
    for r in prows:
        if row_axis is None:
            by_row[None] = r
        else:
            by_row[None if int(r["grouping_row"]) == 1 else int(r["bucket_row"])] = r

    values = [[_pivot_measures(by_row.get(rb), f"c{k}") for k in range(len(cols_m))] if col_axis
              else [_pivot_measures(by_row.get(rb), "all")] for rb, _ in rows_m]
    row_totals = [_pivot_measures(by_row.get(rb), "all") for rb, _ in rows_m]
    col_totals = [_pivot_measures(by_row.get(None), f"c{k}") for k in range(len(cols_m))]
    grand = _pivot_measures(by_row.get(None), "all")

    # Verify every table value against the grouping-set rows (CUBE, or the dice GROUPING SETS).
    def ref_at(rb, cb):
        combo = dict(fixed)
        if row_axis:
            combo[row_axis] = rb
        if col_axis:
            combo[col_axis] = cb
        for a in grouped:
            combo.setdefault(a, None)
        r = reference(combo)
        return measures_of(r) if r is not None else None

    compared = mismatches = 0
    pairs = []
    for i, (rb, _) in enumerate(rows_m):
        pairs += [(values[i][k], ref_at(rb, cb)) for k, (cb, _) in enumerate(cols_m)] if col_axis else []
        pairs.append((row_totals[i], ref_at(rb, None)))
    pairs += [(col_totals[k], ref_at(None, cb)) for k, (cb, _) in enumerate(cols_m)]
    pairs.append((grand, ref_at(None, None)))
    for got, want in pairs:
        compared += 1
        if (got is None) != (want is None) or (got is not None and any(
                _num(got[m]) != _num(want[m]) for m in ("revenue", "quantity")) or (got is not None and (
                got["invoices"] != want["invoices"] or got["lines"] != want["lines"]))):
            mismatches += 1

    header = lambda m: {"id": m["id"], "label": m["label"], "kind": m["kind"]}  # noqa: E731
    table = {
        "kind": kind,
        "measure": state.measure,
        "row_axis": row_axis,
        "col_axis": col_axis,
        "description": description,
        "source": source,
        "rows": [header(m) for _, m in rows_m],
        "cols": [header(m) for _, m in cols_m],
        "values": values,
        "row_totals": row_totals,
        "col_totals": col_totals,
        "grand_total": grand,
        "verification": {"against": "dice GROUPING SETS" if kind == "dice" else "GROUP BY CUBE",
                         "values_compared": compared, "mismatches": mismatches},
    }

    selection = None
    if sel is not None:
        independent = ex.run(Q.totals_statement("selection:total", state, with_selection=True))[0]
        inside = [c for c in base_cells if c["observed"] and _in_selection(c, sel)]
        selection = {
            "kind": sel.kind,
            "label": description,
            "members": {a: [m.id for m in sel.members_on(a)] for a in H.AXES},
            "totals": measures_of(independent) if independent["lines"] else dict(ZERO_MEASURES),
            "cube_totals": ref_at(None, None) or dict(ZERO_MEASURES),
            "cells_sum": {
                "revenue": dec_str(sum((Decimal(c["revenue"]) for c in inside), Decimal(0))),
                "quantity": qty_str(sum((Decimal(c["quantity"]) for c in inside), Decimal(0))),
                "lines": sum(c["lines"] for c in inside),
                "cells": len(inside),
            },
        }
    return table, selection


def _in_selection(cell: Dict[str, Any], sel) -> bool:
    for axis in H.AXES:
        ids = {m.id for m in sel.members_on(axis)}
        if ids and cell["coords"][axis] not in ids:
            return False
    return True


def _integrity(state: OlapState, ex: Executor, grand_row, base_cells, total_cells, grouped, selection,
               table) -> Dict[str, Any]:
    base = ex.run(Q.totals_statement("integrity:base_table", state, with_selection=False))[0]
    roll = ex.run(Q.rollup_statement(state))
    roll_grand = next((r for r in roll if int(r["grouping_year"]) == 1), None)
    years = [r for r in roll if int(r["grouping_year"]) == 0]
    observed = [c for c in base_cells if c["observed"]]
    shown_rev = sum((Decimal(c["revenue"]) for c in observed), Decimal(0))
    shown_qty = sum((Decimal(c["quantity"]) for c in observed), Decimal(0))
    shown_lines = sum(c["lines"] for c in observed)
    g = grand_row or {"revenue": None, "quantity": None, "invoices": 0, "lines": 0}
    rg = roll_grand or {"revenue": None, "quantity": None, "invoices": 0, "lines": 0}

    checks = []
    rev = [_num(base["revenue"]), _num(rg["revenue"]), _num(g["revenue"]), shown_rev]
    checks.append(_check("grand_total.revenue", "Revenue: base table = ROLLUP = grouping sets () = sum of displayed cells",
                         {"base_table": dec_str(rev[0]), "rollup": dec_str(rev[1]), "grouping_sets": dec_str(rev[2]),
                          "displayed_cells": dec_str(rev[3])}, _all_equal(rev), measure="revenue",
                         detail="Exact DECIMAL comparison at the warehouse scale (6 decimal places)."))
    qty = [_num(base["quantity"]), _num(rg["quantity"]), _num(g["quantity"]), shown_qty]
    checks.append(_check("grand_total.quantity", "Quantity: base table = ROLLUP = grouping sets () = sum of displayed cells",
                         {"base_table": qty_str(qty[0]), "rollup": qty_str(qty[1]), "grouping_sets": qty_str(qty[2]),
                          "displayed_cells": qty_str(qty[3])}, _all_equal(qty), measure="quantity"))
    inv = [int(base["invoices"] or 0), int(rg["invoices"] or 0), int(g["invoices"] or 0)]
    checks.append(_check("grand_total.invoices", "Distinct invoices: base table = ROLLUP = grouping sets ()",
                         {"base_table": inv[0], "rollup": inv[1], "grouping_sets": inv[2],
                          "sum_of_cells": sum(c["invoices"] for c in observed)}, _all_equal(inv), measure="invoices",
                         detail="COUNT(DISTINCT invoice_no) is not additive: an invoice spanning several cells is "
                                "counted once in the total, so the sum of cell counts is shown for information only."))
    lines = [int(base["lines"] or 0), int(rg["lines"] or 0), int(g["lines"] or 0), shown_lines]
    checks.append(_check("grand_total.lines", "Fact lines: base table = ROLLUP = grouping sets () = sum of displayed cells",
                         {"base_table": lines[0], "rollup": lines[1], "grouping_sets": lines[2], "displayed_cells": lines[3]},
                         _all_equal(lines), measure="lines"))
    yr_rev = sum((_num(r["revenue"]) for r in years), Decimal(0))
    yr_qty = sum((_num(r["quantity"]) for r in years), Decimal(0))
    checks.append(_check("rollup.years", "ROLLUP: the year rows add up to the ROLLUP grand total (revenue, quantity)",
                         {"years": len(years), "sum_of_years_revenue": dec_str(yr_rev), "rollup_revenue": dec_str(rev[1]),
                          "sum_of_years_quantity": qty_str(yr_qty), "rollup_quantity": qty_str(qty[1])},
                         yr_rev == rev[1] and yr_qty == qty[1]))

    # Every subtotal / grand-total cell of the CUBE equals the sum of its base cells.
    acc: Dict[str, List[Decimal]] = {}
    for cell in observed:
        for subset in _subsets(grouped):
            key = H.cell_id({a: (H.ALL_ID if a in subset else cell["coords"][a]) for a in H.AXES})
            slot = acc.setdefault(key, [Decimal(0), Decimal(0), 0])
            slot[0] += Decimal(cell["revenue"])
            slot[1] += Decimal(cell["quantity"])
            slot[2] += cell["lines"]
    mismatches = 0
    checked = 0
    for cell in total_cells:
        if not cell["observed"]:
            if cell["id"] in acc:
                mismatches += 1
            continue
        checked += 1
        s = acc.get(cell["id"], [Decimal(0), Decimal(0), 0])
        if s[0] != Decimal(cell["revenue"]) or s[1] != Decimal(cell["quantity"]) or s[2] != cell["lines"]:
            mismatches += 1
    checks.append(_check("cube.subtotals", "CUBE: every subtotal equals the sum of its base cells (revenue, quantity, lines)",
                         {"subtotals_checked": checked, "mismatches": mismatches}, mismatches == 0,
                         detail="Grand totals come from the () grouping set, never from adding overlapping subtotals."))

    ver = table["verification"]
    checks.append(_check("table.pivot", f"2D table: conditional-aggregation pivot = {ver['against']} rows",
                         {"values_compared": ver["values_compared"], "mismatches": ver["mismatches"]},
                         ver["mismatches"] == 0,
                         detail="Every table value, row total, column total and the grand total is compared exactly."))

    if selection is not None:
        st, ct, cs = selection["totals"], selection["cube_totals"], selection["cells_sum"]
        checks.append(_check("selection.revenue", f"{selection['kind'].title()}: filtered SQL = cube result = sum of selected cells (revenue)",
                             {"filtered_sql": st["revenue"], "cube": ct["revenue"], "selected_cells": cs["revenue"]},
                             _all_equal([_num(st["revenue"]), _num(ct["revenue"]), _num(cs["revenue"])]), measure="revenue"))
        checks.append(_check("selection.quantity", f"{selection['kind'].title()}: filtered SQL = cube result = sum of selected cells (quantity)",
                             {"filtered_sql": st["quantity"], "cube": ct["quantity"], "selected_cells": cs["quantity"]},
                             _all_equal([_num(st["quantity"]), _num(ct["quantity"]), _num(cs["quantity"])]), measure="quantity"))
        checks.append(_check("selection.invoices", f"{selection['kind'].title()}: filtered SQL = cube result (distinct invoices)",
                             {"filtered_sql": st["invoices"], "cube": ct["invoices"]}, st["invoices"] == ct["invoices"],
                             measure="invoices"))
    return {"passed": all(c["passed"] for c in checks), "checks": checks,
            "scope": "customer filter" if state.customers else "all loaded lines"}


# ── public API ───────────────────────────────────────────────────────────────

def view_for(ctx: DatasetContext, state: OlapState, ex: Executor, caps: Dict[str, Any]) -> Dict[str, Any]:
    """Cached view for a state (keyed by dataset version + query key)."""
    key = (ctx.dataset_id, ctx.version, state.query_key())
    hit = VIEW_CACHE.get(key)
    if hit is not None:
        view = dict(hit)
        view["sql"] = [dict(s, cached=True) for s in hit["sql"]]
        view["served_from_cache"] = True
    else:
        view = build_view(ctx, state, ex, caps)
        view["served_from_cache"] = False
        VIEW_CACHE.put(key, view)
    if isinstance(state.focus, CellFocus) and not any(c["id"] == state.focus.cell.id for c in view["cells"]):
        raise MemberNotVisible("The focused cell is not part of this view.", hint="Clear the focus.")
    return view


def view_index(view: Dict[str, Any], caps: Dict[str, Any]) -> ViewIndex:
    members: Dict[str, Dict[str, MemberInfo]] = {}
    for axis, ax in view["axes"].items():
        entries = {}
        for m in ax["members"]:
            ref = MemberRef(level=m["level"], key=m["key"]) if m["kind"] == "member" else None
            entries[m["id"]] = MemberInfo(m["id"], m["kind"], ref, m.get("observed", True))
        members[axis] = entries
    cells = {c["id"]: CellInfo(c["id"], c["kind"], c["observed"]) for c in view["cells"]}
    return ViewIndex(members, cells, geo_available=caps["geo"]["available"])


def reconcile(ctx: DatasetContext, transition: Transition, ex: Executor) -> Optional[Dict[str, Any]]:
    spec = transition.reconcile
    if spec is None:
        return None
    rows = ex.run(Q.reconcile_statement(transition.state, spec.axis, spec.parent_level, spec.child_level, spec.parent_keys))
    out = []
    mismatches = 0
    for r in rows:
        ok = _num(r["parent_revenue"]) == _num(r["children_revenue"]) and \
            _num(r["parent_quantity"]) == _num(r["children_quantity"])
        mismatches += 0 if ok else 1
        pkey = r["parent_key"]
        if spec.parent_level == "all":
            pid, plabel = H.ALL_ID, f"All {H.AXIS_TITLES[spec.axis].lower()}"
        else:
            pid = H.member_id(spec.parent_level, pkey)
            plabel = H.time_label(pkey) if spec.axis == "time" else ("Unknown country" if pkey is None else pkey)
        out.append({
            "parent_id": pid, "parent_label": plabel, "children": int(r["children"]), "passed": ok,
            "revenue": {"parent": dec_str(r["parent_revenue"]), "children_sum": dec_str(r["children_revenue"])},
            "quantity": {"parent": qty_str(r["parent_quantity"]), "children_sum": qty_str(r["children_quantity"])},
            "invoices": {"parent": int(r["parent_invoices"]), "children_sum": int(r["children_invoices_sum"])},
        })
    out.sort(key=lambda x: Decimal(x["revenue"]["parent"] or 0), reverse=True)
    return {
        "axis": spec.axis, "parent_level": spec.parent_level, "child_level": spec.child_level,
        "parents_checked": len(out), "mismatches": mismatches, "passed": mismatches == 0 and bool(out),
        "rows": out[:50],
        "invoice_note": "Distinct invoices are not additive: an invoice can appear under several children, so the "
                        "sum of the children's counts may exceed the parent's count. Only revenue and quantity must "
                        "reconcile exactly.",
    }
