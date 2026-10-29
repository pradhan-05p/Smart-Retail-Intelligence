"""
OLAP operations as pure, deterministic state transitions.

``apply_operation(state, operation, view, initial)`` returns a ``Transition`` whose
``state`` is a new immutable ``OlapState``. Nothing here touches SQL: the only data
input is a ``ViewIndex`` (the members and cells of the *current* view), used to
check that an operation names something the user can actually see. The engine
then derives SQL and results from the new state.

Semantics
---------
rollup     one level up on an axis. With member-level expansions the deepest
           expansions collapse first; ``member`` collapses that member's parent.
           Focus is cleared, so the whole cube stays lit.
drilldown  one level down. Without ``member`` the whole axis descends; with a
           member, that member is replaced by its children (mixed levels) and the
           children become the focus.
slice      one member of one axis; dice: member sets on >= 2 axes. Both filter
           the analytical result and keep the remaining cells as context.
pivot      swaps two axes or rotates all three; data and totals are unchanged.
cube       shows or hides the CUBE subtotal / grand-total cells.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from src.config import settings

from src.olap import hierarchy as H
from src.olap.errors import (CapabilityUnavailable, InvalidOperation, MemberNotVisible,
                             SelectionConflict)
from src.olap.state import (Axis, CellFocus, CellRef, DiceSelection, DrillFocus, Expanded, HeightMode,
                            Measure, MemberRef, OlapState, SliceSelection, TopN)


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RollUp(_Op):
    op: Literal["rollup"]
    axis: Axis
    member: Optional[MemberRef] = None


class DrillDown(_Op):
    op: Literal["drilldown"]
    axis: Axis
    member: Optional[MemberRef] = None


class Slice(_Op):
    op: Literal["slice"]
    axis: Axis
    member: MemberRef


class Dice(_Op):
    op: Literal["dice"]
    time: Tuple[MemberRef, ...] = ()
    geo: Tuple[MemberRef, ...] = ()
    product: Tuple[MemberRef, ...] = ()

    @field_validator("time", "geo", "product")
    @classmethod
    def _unique(cls, members: Tuple[MemberRef, ...]) -> Tuple[MemberRef, ...]:
        if len({m.id for m in members}) != len(members):
            raise ValueError("Dice members must be unique.")
        return members


class ClearSelection(_Op):
    op: Literal["clear_selection"]


class Pivot(_Op):
    op: Literal["pivot"]
    swap: Optional[Tuple[Axis, Axis]] = None
    rotate: Optional[Literal["forward", "backward"]] = None

    @model_validator(mode="after")
    def _one_kind(self) -> "Pivot":
        if (self.swap is None) == (self.rotate is None):
            raise ValueError("A pivot needs either 'swap' (two axes) or 'rotate'.")
        if self.swap is not None and self.swap[0] == self.swap[1]:
            raise ValueError("Swap two different axes.")
        return self


class Cube(_Op):
    op: Literal["cube"]
    show_totals: bool


class FocusCell(_Op):
    op: Literal["focus_cell"]
    cell: CellRef


class ClearFocus(_Op):
    op: Literal["clear_focus"]


class SetMeasure(_Op):
    op: Literal["set_measure"]
    measure: Measure


class SetTopN(_Op):
    op: Literal["set_top_n"]
    time: Optional[int] = Field(None, ge=1, le=settings.OLAP_MAX_TOP_N)
    geo: Optional[int] = Field(None, ge=1, le=settings.OLAP_MAX_TOP_N)
    product: Optional[int] = Field(None, ge=1, le=settings.OLAP_MAX_TOP_N)


class SetView(_Op):
    op: Literal["set_view"]
    height_mode: Optional[HeightMode] = None
    hide_context: Optional[bool] = None


class FilterCustomers(_Op):
    op: Literal["filter_customers"]
    customers: Tuple[Optional[str], ...] = ()


class Reset(_Op):
    op: Literal["reset"]


Operation = Annotated[
    Union[RollUp, DrillDown, Slice, Dice, ClearSelection, Pivot, Cube, FocusCell, ClearFocus,
          SetMeasure, SetTopN, SetView, FilterCustomers, Reset],
    Field(discriminator="op"),
]

QUERY_NEUTRAL_OPS = {"focus_cell", "clear_focus", "set_view"}


# ── Current-view index (what the user can see) ───────────────────────────────

@dataclass(frozen=True)
class MemberInfo:
    id: str
    kind: str                    # member | other | all
    ref: Optional[MemberRef]
    observed: bool = True


@dataclass(frozen=True)
class CellInfo:
    id: str
    kind: str                    # base | subtotal | grand_total
    observed: bool


@dataclass
class ViewIndex:
    members: Dict[str, Dict[str, MemberInfo]]
    cells: Dict[str, CellInfo]
    geo_available: bool = True

    def member(self, axis: str, ref: MemberRef) -> MemberInfo:
        info = self.members.get(axis, {}).get(ref.id)
        if info is None or info.kind != "member":
            raise MemberNotVisible(f"'{ref.id}' is not a visible {H.AXIS_TITLES[axis]} member of the current view.",
                                   hint="Choose a member shown on the axis, or increase Top-N.")
        return info


@dataclass(frozen=True)
class ReconcileSpec:
    """Parent/child pair to reconcile in SQL after a roll-up or drill-down."""

    axis: str
    parent_level: str                     # 'all' for the axis grand total
    child_level: str
    parent_keys: Optional[Tuple[str, ...]] = None   # None = every parent at parent_level


@dataclass
class Transition:
    state: OlapState
    operation: str
    summary: str
    reconcile: Optional[ReconcileSpec] = None
    notes: List[str] = field(default_factory=list)


# ── helpers ──────────────────────────────────────────────────────────────────

def _label(axis: str, key: Optional[str]) -> str:
    if axis == "time" and key:
        return H.time_label(key)
    return "Unknown" if key is None else key


def _level_title(level: str) -> str:
    return H.LEVEL_TITLES[level]


def _check_no_selection(state: OlapState, axis: str, what: str) -> None:
    if state.selection is not None and state.selection.members_on(axis):
        kind = state.selection.kind
        raise SelectionConflict(
            f"{what} would change the {H.AXIS_TITLES[axis]} members used by the active {kind}.",
            hint=f"Clear the {kind} first.",
        )


def _without_cell_focus(state: OlapState):
    return None if isinstance(state.focus, CellFocus) else state.focus


# ── operations ───────────────────────────────────────────────────────────────

def _rollup(state: OlapState, op: RollUp, view: ViewIndex) -> Transition:
    axis = op.axis
    _check_no_selection(state, axis, "Rolling up")
    expanded = list(state.expanded.time)
    base = getattr(state.levels, axis)

    if op.member is not None and axis == "time" and op.member.key in expanded:
        # "Up" from a drill-down: collapse this expanded member (and anything expanded below it).
        target = op.member.key
        kept = [k for k in expanded if k != target and not H.is_time_ancestor(target, k)]
        new = state.model_copy(update={"expanded": Expanded(time=tuple(kept)), "focus": None})
        return Transition(
            OlapState.model_validate(new.model_dump()), "rollup",
            f"Rolled the {_level_title(H.child_level('time', op.member.level)).lower()}s of "
            f"{_label(axis, target)} back up into {_label(axis, target)}.",
            ReconcileSpec(axis, op.member.level, H.child_level("time", op.member.level), (target,)),
        )

    if op.member is not None:
        view.member(axis, op.member)
        parent = H.time_parent(op.member.key) if axis == "time" else None
        if parent is None or parent not in expanded:
            raise InvalidOperation(
                f"'{_label(axis, op.member.key)}' is at the {_level_title(base).lower()} base level of "
                f"{H.AXIS_TITLES[axis]}; roll up the whole axis instead.")
        kept = [k for k in expanded if k != parent and not H.is_time_ancestor(parent, k)]
        new = state.model_copy(update={"expanded": Expanded(time=tuple(kept)), "focus": None})
        return Transition(
            OlapState.model_validate(new.model_dump()), "rollup",
            f"Rolled {_label(axis, op.member.key)} and its siblings up into {_label(axis, parent)}.",
            ReconcileSpec(axis, H.time_level_of(parent), op.member.level, (parent,)),
        )

    if axis == "time" and expanded:
        depth = max(H.level_index("time", H.time_level_of(k)) for k in expanded)
        parents = tuple(k for k in expanded if H.level_index("time", H.time_level_of(k)) == depth)
        kept = [k for k in expanded if H.level_index("time", H.time_level_of(k)) < depth]
        parent_level = H.LEVELS["time"][depth]
        new = state.model_copy(update={"expanded": Expanded(time=tuple(kept)), "focus": None})
        names = ", ".join(_label("time", p) for p in parents)
        return Transition(OlapState.model_validate(new.model_dump()), "rollup",
                          f"Collapsed the drill-down of {names} back to {_level_title(parent_level).lower()} level.",
                          ReconcileSpec("time", parent_level, H.child_level("time", parent_level), parents))

    if base == "all":
        raise InvalidOperation(f"{H.AXIS_TITLES[axis]} is already rolled up to All.")
    new_level = H.parent_level(axis, base)
    levels = state.levels.model_copy(update={axis: new_level})
    new = state.model_copy(update={"levels": levels, "focus": None})
    target = "All" if new_level == "all" else _level_title(new_level)
    return Transition(OlapState.model_validate(new.model_dump()), "rollup",
                      f"Rolled {H.AXIS_TITLES[axis]} up from {_level_title(base)} to {target}.",
                      ReconcileSpec(axis, new_level, base))


def _drilldown(state: OlapState, op: DrillDown, view: ViewIndex) -> Transition:
    axis = op.axis
    _check_no_selection(state, axis, "Drilling down")
    if axis == "geo" and not view.geo_available:
        raise CapabilityUnavailable("This dataset has no usable country values, so Geography cannot be drilled.")
    base = getattr(state.levels, axis)

    if base == "all":
        if op.member is not None:
            raise InvalidOperation(f"{H.AXIS_TITLES[axis]} is rolled up to All; drill without a member.")
        new_level = H.child_level(axis, "all")
        levels = state.levels.model_copy(update={axis: new_level})
        new = state.model_copy(update={"levels": levels, "focus": None})
        return Transition(OlapState.model_validate(new.model_dump()), "drilldown",
                          f"Drilled {H.AXIS_TITLES[axis]} down from All to {_level_title(new_level)}.",
                          ReconcileSpec(axis, "all", new_level))

    if op.member is None:
        new_level = H.child_level(axis, base)
        if new_level is None:
            raise InvalidOperation(f"{_level_title(base)} is the finest {H.AXIS_TITLES[axis]} level.")
        keep = tuple(k for k in state.expanded.time
                     if H.level_index("time", H.time_level_of(k)) >= H.level_index("time", new_level)) \
            if axis == "time" else ()
        levels = state.levels.model_copy(update={axis: new_level})
        expanded = Expanded(time=keep) if axis == "time" else state.expanded
        new = state.model_copy(update={"levels": levels, "expanded": expanded, "focus": None})
        return Transition(OlapState.model_validate(new.model_dump()), "drilldown",
                          f"Drilled {H.AXIS_TITLES[axis]} down from {_level_title(base)} to {_level_title(new_level)}.",
                          ReconcileSpec(axis, base, new_level))

    member = op.member
    view.member(axis, member)
    child = H.child_level(axis, member.level)
    if axis != "time" or child is None:
        raise InvalidOperation(f"{_level_title(member.level)} is the finest {H.AXIS_TITLES[axis]} level; "
                               f"'{_label(axis, member.key)}' has no children.")
    expanded = Expanded(time=state.expanded.time + (member.key,))
    new = state.model_copy(update={"expanded": expanded, "focus": DrillFocus(axis=axis, member=member)})
    return Transition(OlapState.model_validate(new.model_dump()), "drilldown",
                      f"Replaced {_label(axis, member.key)} by its {_level_title(child).lower()}s.",
                      ReconcileSpec(axis, member.level, child, (member.key,)))


def _focus_after_selection(state: OlapState, axes: List[str]):
    focus = _without_cell_focus(state)
    if isinstance(focus, DrillFocus) and focus.axis in axes:
        return None
    return focus


def _slice(state: OlapState, op: Slice, view: ViewIndex) -> Transition:
    if state.collapsed(op.axis):
        raise InvalidOperation(f"{H.AXIS_TITLES[op.axis]} is rolled up to All; drill down before slicing it.")
    view.member(op.axis, op.member)
    new = state.model_copy(update={"selection": SliceSelection(axis=op.axis, member=op.member),
                                   "focus": _focus_after_selection(state, [op.axis])})
    return Transition(OlapState.model_validate(new.model_dump()), "slice",
                      f"Sliced {H.AXIS_TITLES[op.axis]} = {_label(op.axis, op.member.key)}.")


def _dice(state: OlapState, op: Dice, view: ViewIndex) -> Transition:
    axes = [axis for axis in H.AXES if getattr(op, axis)]
    if len(axes) < 2:
        raise InvalidOperation("A dice needs members on at least two axes; use Slice for a single member.")
    for axis in axes:
        if state.collapsed(axis):
            raise InvalidOperation(f"{H.AXIS_TITLES[axis]} is rolled up to All; drill down before dicing it.")
        for member in getattr(op, axis):
            view.member(axis, member)
    selection = DiceSelection(**{axis: getattr(op, axis) for axis in H.AXES})
    new = state.model_copy(update={"selection": selection, "focus": _focus_after_selection(state, axes)})
    parts = [f"{H.AXIS_TITLES[a]} ({len(getattr(op, a))})" for a in axes]
    return Transition(OlapState.model_validate(new.model_dump()), "dice", "Diced " + " x ".join(parts) + ".")


def _pivot(state: OlapState, op: Pivot) -> Transition:
    order = list(state.axis_order)
    if op.swap is not None:
        a, b = op.swap
        i, j = order.index(a), order.index(b)
        order[i], order[j] = order[j], order[i]
        summary = f"Swapped {H.AXIS_TITLES[a]} and {H.AXIS_TITLES[b]}."
    elif op.rotate == "forward":
        order = order[-1:] + order[:-1]
        summary = "Rotated the axes forward."
    else:
        order = order[1:] + order[:1]
        summary = "Rotated the axes backward."
    new = state.model_copy(update={"axis_order": tuple(order)})
    xyz = ", ".join(f"{p} = {H.AXIS_TITLES[a]}" for p, a in zip("XYZ", order))
    return Transition(OlapState.model_validate(new.model_dump()), "pivot", f"{summary} Now {xyz}.")


def apply_operation(state: OlapState, op, view: ViewIndex, initial: Optional[OlapState] = None) -> Transition:
    """Pure transition. ``view`` is the index of the view produced by ``state``."""
    try:
        return _apply(state, op, view, initial)
    except ValidationError as exc:  # a new state that fails validation is a bad request, not a 500
        raise InvalidOperation(exc.errors()[0]["msg"].removeprefix("Value error, ")) from None


def _apply(state: OlapState, op, view: ViewIndex, initial: Optional[OlapState]) -> Transition:
    kind = op.op
    if kind == "rollup":
        return _rollup(state, op, view)
    if kind == "drilldown":
        return _drilldown(state, op, view)
    if kind == "slice":
        return _slice(state, op, view)
    if kind == "dice":
        return _dice(state, op, view)
    if kind == "clear_selection":
        if state.selection is None:
            raise InvalidOperation("There is no slice or dice to clear.")
        new = state.model_copy(update={"selection": None})
        return Transition(OlapState.model_validate(new.model_dump()), kind, f"Cleared the {state.selection.kind}.")
    if kind == "pivot":
        return _pivot(state, op)
    if kind == "cube":
        focus = state.focus
        if not op.show_totals and isinstance(focus, CellFocus) and "~all" in focus.cell.as_dict().values():
            focus = None
        new = state.model_copy(update={"show_totals": op.show_totals, "focus": focus})
        return Transition(OlapState.model_validate(new.model_dump()), kind,
                          "Showing CUBE subtotals and the grand total." if op.show_totals else "Hid the CUBE totals.")
    if kind == "focus_cell":
        info = view.cells.get(op.cell.id)
        if info is None:
            raise MemberNotVisible("That cell is not part of the current view.")
        if not info.observed:
            raise InvalidOperation("That combination has no recorded sales, so it has nothing to focus.")
        new = state.model_copy(update={"focus": CellFocus(cell=op.cell)})
        return Transition(OlapState.model_validate(new.model_dump()), kind, "Focused the cells behind the selected value.")
    if kind == "clear_focus":
        new = state.model_copy(update={"focus": None})
        return Transition(OlapState.model_validate(new.model_dump()), kind, "Cleared the focus.")
    if kind == "set_measure":
        new = state.model_copy(update={"measure": op.measure, "focus": _without_cell_focus(state)})
        return Transition(OlapState.model_validate(new.model_dump()), kind, f"Measure set to {op.measure}.")
    if kind == "set_top_n":
        values = {axis: v if (v := getattr(op, axis)) is not None else getattr(state.top_n, axis) for axis in H.AXES}
        new = state.model_copy(update={"top_n": TopN(**values), "focus": _without_cell_focus(state)})
        return Transition(OlapState.model_validate(new.model_dump()), kind,
                          "Top-N set to " + ", ".join(f"{H.AXIS_TITLES[a]} {values[a]}" for a in H.AXES) + ".")
    if kind == "set_view":
        update = {k: v for k, v in (("height_mode", op.height_mode), ("hide_context", op.hide_context)) if v is not None}
        new = state.model_copy(update=update)
        return Transition(OlapState.model_validate(new.model_dump()), kind, "View options updated.")
    if kind == "filter_customers":
        new = state.model_copy(update={"customers": op.customers, "focus": _without_cell_focus(state)})
        summary = (f"Filtered to {len(op.customers)} customer(s)." if op.customers else "Removed the customer filter.")
        return Transition(OlapState.model_validate(new.model_dump()), kind, summary)
    if kind == "reset":
        if initial is None:
            raise InvalidOperation("Reset needs the dataset's initial state.")
        return Transition(initial, kind, "Reset the cube to its initial view.")
    raise InvalidOperation(f"Unknown operation '{kind}'.")  # pragma: no cover - guarded by the union
