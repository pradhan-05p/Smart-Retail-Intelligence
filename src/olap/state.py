"""
Canonical OLAP state model (schema version 1).

One immutable, validated object describes everything the cube shows. Operations are
pure transitions ``new_state = apply_operation(state, operation)`` (see
``operations.py``); the engine derives SQL and results from the state alone, and the
browser derives its scene from the state plus the documented query result.

Fields
------
``dataset_id``   the selected dataset (required; there is no default dataset).
``levels``       base hierarchy level per spatial axis.
``expanded``     member-specific drill-down: time members replaced by their children
                 (mixed levels, e.g. 2009 | 2010-Q1..Q4 | 2011).
``customers``    customer filter (scope). Customer is a filter dimension, not an axis.
                 ``None`` stands for the explicit Unknown customer member.
``selection``    slice (one member of one axis) or dice (member sets on >= 2 axes).
                 Filters the analytical result; the cube keeps the surrounding cells
                 as context.
``focus``        purely visual focus: the children of a drilled member, or the cells
                 contributing to a clicked cell.
``axis_order``   which axis is drawn on X, Y and Z (pivot).
``measure``      revenue = SUM(total_revenue), quantity = SUM(quantity),
                 invoices = COUNT(DISTINCT invoice_no).
``show_totals``  include CUBE subtotal and grand-total cells.
``top_n``        visible members per axis; the rest are aggregated into "Other".
``height_mode``  uniform cubes, or cell size proportional to the measure.
``hide_context`` hide (instead of dim) cells outside the selection/focus.

History (undo/redo) is a list of these states kept by the client.
"""

from __future__ import annotations

import hashlib
import json
from typing import Annotated, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from src.config import settings
from src.olap import hierarchy as H

Axis = Literal["time", "geo", "product"]
Measure = Literal["revenue", "quantity", "invoices"]
HeightMode = Literal["uniform", "linear", "sqrt", "log"]
MemberLevel = Literal["year", "quarter", "month", "day", "country", "product"]

MEASURES: Tuple[str, ...] = ("revenue", "quantity", "invoices")
MAX_EXPANDED = 64
MAX_CUSTOMERS = 200


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MemberRef(_Model):
    """A dimension member: its level plus its natural key (null only for the Unknown country)."""

    level: MemberLevel
    key: Optional[str] = Field(..., max_length=H.MAX_KEY_LENGTH)

    @model_validator(mode="after")
    def _check(self) -> "MemberRef":
        error = H.validate_member_key(self.axis, self.level, self.key)
        if error:
            raise ValueError(error)
        return self

    @property
    def axis(self) -> str:
        return H.AXIS_OF_LEVEL[self.level]

    @property
    def id(self) -> str:
        return H.member_id(self.level, self.key)


class Levels(_Model):
    time: Literal["all", "year", "quarter", "month", "day"] = "year"
    geo: Literal["all", "country"] = "country"
    product: Literal["all", "product"] = "product"


class Expanded(_Model):
    """Members replaced by their children. Only the time hierarchy has intermediate levels."""

    time: Tuple[str, ...] = Field((), max_length=MAX_EXPANDED)
    geo: Tuple[str, ...] = Field((), max_length=0)
    product: Tuple[str, ...] = Field((), max_length=0)

    @field_validator("time")
    @classmethod
    def _time_keys(cls, keys: Tuple[str, ...]) -> Tuple[str, ...]:
        for key in keys:
            level = H.time_level_of(key)
            if level not in ("year", "quarter", "month"):
                raise ValueError(f"'{key}' cannot be expanded (days are the finest time level).")
        if len(set(keys)) != len(keys):
            raise ValueError("Expanded members must be unique.")
        return tuple(sorted(keys, key=H.time_sort_key))


def _top_n_field(default: int):
    return Field(default, ge=1, le=settings.OLAP_MAX_TOP_N)


class TopN(_Model):
    time: int = _top_n_field(12)
    geo: int = _top_n_field(8)
    product: int = _top_n_field(8)


class SliceSelection(_Model):
    kind: Literal["slice"] = "slice"
    axis: Axis
    member: MemberRef

    @model_validator(mode="after")
    def _check(self) -> "SliceSelection":
        if self.member.axis != self.axis:
            raise ValueError(f"A {self.member.level} member cannot slice the {self.axis} axis.")
        return self

    def members_on(self, axis: str) -> Tuple[MemberRef, ...]:
        return (self.member,) if axis == self.axis else ()


class DiceSelection(_Model):
    kind: Literal["dice"] = "dice"
    time: Tuple[MemberRef, ...] = Field((), max_length=settings.OLAP_MAX_TOP_N * 2)
    geo: Tuple[MemberRef, ...] = Field((), max_length=settings.OLAP_MAX_TOP_N * 2)
    product: Tuple[MemberRef, ...] = Field((), max_length=settings.OLAP_MAX_TOP_N * 2)

    @field_validator("time", "geo", "product")
    @classmethod
    def _members(cls, members: Tuple[MemberRef, ...], info: ValidationInfo) -> Tuple[MemberRef, ...]:
        axis = info.field_name
        if any(m.axis != axis for m in members):
            raise ValueError(f"Dice members for the {axis} axis must be {axis} members.")
        ids = [m.id for m in members]
        if len(set(ids)) != len(ids):
            raise ValueError("Dice members must be unique.")
        return tuple(sorted(members, key=lambda m: m.id))

    @model_validator(mode="after")
    def _two_axes(self) -> "DiceSelection":
        if sum(1 for axis in H.AXES if getattr(self, axis)) < 2:
            raise ValueError("A dice needs member sets on at least two axes (use slice for one member).")
        return self

    def members_on(self, axis: str) -> Tuple[MemberRef, ...]:
        return getattr(self, axis)


Selection = Annotated[Union[SliceSelection, DiceSelection], Field(discriminator="kind")]


class CellRef(_Model):
    """Semantic coordinates of a cell: one member ID per axis ('~all' for totals, '~other')."""

    time: str = Field(..., max_length=H.MAX_KEY_LENGTH + 32)
    geo: str = Field(..., max_length=H.MAX_KEY_LENGTH + 32)
    product: str = Field(..., max_length=H.MAX_KEY_LENGTH + 32)

    @model_validator(mode="after")
    def _check(self) -> "CellRef":
        for axis in H.AXES:
            mid = getattr(self, axis)
            try:
                level, _ = H.parse_member_id(mid)
            except ValueError:
                raise ValueError(f"Malformed {axis} member id.") from None
            if level not in ("all", "other") and H.AXIS_OF_LEVEL[level] != axis:
                raise ValueError(f"'{mid}' is not a {axis} member.")
        return self

    def as_dict(self) -> Dict[str, str]:
        return {axis: getattr(self, axis) for axis in H.AXES}

    @property
    def id(self) -> str:
        return H.cell_id(self.as_dict())


class DrillFocus(_Model):
    kind: Literal["drill"] = "drill"
    axis: Axis
    member: MemberRef


class CellFocus(_Model):
    kind: Literal["cell"] = "cell"
    cell: CellRef


Focus = Annotated[Union[DrillFocus, CellFocus], Field(discriminator="kind")]


def _customer_sort(value: Optional[str]) -> Tuple[int, str]:
    return (0, "") if value is None else (1, value)


class OlapState(_Model):
    schema_version: Literal[1] = 1
    # Required by every query; validated (format, existence, readiness) when the dataset is resolved,
    # so a missing or malformed ID yields the API's 400 dataset_not_selected / invalid_dataset_id errors.
    dataset_id: Optional[str] = Field(None, max_length=64)
    levels: Levels = Levels()
    expanded: Expanded = Expanded()
    customers: Tuple[Optional[str], ...] = Field((), max_length=MAX_CUSTOMERS)
    selection: Optional[Selection] = None
    focus: Optional[Focus] = None
    axis_order: Tuple[Axis, Axis, Axis] = ("time", "geo", "product")
    measure: Measure = "revenue"
    show_totals: bool = False
    top_n: TopN = TopN()
    height_mode: HeightMode = "uniform"
    hide_context: bool = False

    @field_validator("customers")
    @classmethod
    def _customers(cls, values: Tuple[Optional[str], ...]) -> Tuple[Optional[str], ...]:
        for v in values:
            if v is not None and (not v or len(v) > H.MAX_KEY_LENGTH):
                raise ValueError(f"Customer IDs must be 1-{H.MAX_KEY_LENGTH} characters.")
        if len(set(values)) != len(values):
            raise ValueError("Customer filter values must be unique.")
        return tuple(sorted(values, key=_customer_sort))

    @field_validator("axis_order")
    @classmethod
    def _axis_order(cls, value: Tuple[str, str, str]) -> Tuple[str, str, str]:
        if sorted(value) != sorted(H.AXES):
            raise ValueError("axis_order must be a permutation of time, geo and product.")
        return value

    @model_validator(mode="after")
    def _consistency(self) -> "OlapState":
        base = self.levels.time
        expanded = set(self.expanded.time)
        if expanded and base == "all":
            raise ValueError("Time members cannot be expanded while the time axis is rolled up to All.")
        for key in self.expanded.time:
            lv = H.time_level_of(key)
            if H.level_index("time", lv) < H.level_index("time", base):
                raise ValueError(f"'{key}' is above the time base level '{base}'.")
            for anc in H.time_ancestors(key):
                if H.level_index("time", H.time_level_of(anc)) >= H.level_index("time", base) and anc not in expanded:
                    raise ValueError(f"'{key}' can only be expanded after its parent '{anc}'.")
        if self.selection is not None:
            for axis in H.AXES:
                for member in self.selection.members_on(axis):
                    if not self.is_displayable(member):
                        raise ValueError(f"Selected member '{member.id}' is not shown at the current levels.")
        if isinstance(self.focus, DrillFocus):
            if self.focus.member.axis != self.focus.axis or self.focus.member.key not in expanded:
                raise ValueError("A drill focus must name an expanded member of its axis.")
        return self

    # ── helpers ──────────────────────────────────────────────────────────────

    def collapsed(self, axis: str) -> bool:
        """The axis is aggregated to its All member (not grouped)."""
        return getattr(self.levels, axis) == "all"

    def is_displayable(self, member: MemberRef) -> bool:
        """Whether the member is shown on its axis at the current levels and expansions."""
        axis = member.axis
        base = getattr(self.levels, axis)
        if base == "all":
            return False
        if axis != "time":
            return member.level == base
        if member.key in self.expanded.time:
            return False
        if H.level_index("time", member.level) < H.level_index("time", base):
            return False
        for anc in H.time_ancestors(member.key):
            if H.level_index("time", H.time_level_of(anc)) >= H.level_index("time", base) and anc not in self.expanded.time:
                return False
        return True

    def query_key(self) -> str:
        """Hash of everything that affects the query result (focus and view options excluded)."""
        payload = self.model_dump(mode="json", exclude={"focus", "height_mode", "hide_context"})
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]

    def pinned_keys(self, axis: str) -> List[Optional[str]]:
        """Members that must stay visible regardless of top-N: selected members and drilled children."""
        keys: List[Optional[str]] = []
        if self.selection is not None:
            keys.extend(m.key for m in self.selection.members_on(axis))
        if axis == "time":
            for key in self.expanded.time:
                keys.extend(child for child in H.time_children(key) if child not in self.expanded.time)
        seen, out = set(), []
        for k in keys:
            if k not in seen:
                seen.add(k)
                out.append(k)
        return out


def initial_levels(capabilities: Dict) -> Levels:
    return Levels(
        time=capabilities["time"]["default_level"],
        geo="country" if capabilities["geo"]["available"] else "all",
        product="product",
    )
