"""
Dimension hierarchies of the cube.

Spatial axes and their hierarchies (fixed by the warehouse schema):

* ``time``    All -> Year -> Quarter -> Month -> Day   (from ``dim_date``)
* ``geo``     All -> Country                           (from ``dim_geography``)
* ``product`` All -> Product (stock code)               (from ``dim_product``)

Customer is a filter dimension only (``dim_customer``), never a spatial axis.

Member keys are derived from the data, never from fixed lists:

* year ``"2010"``, quarter ``"2010-Q1"``, month ``"2010-01"``, day ``"2010-01-15"``
  (the formats are disjoint, so a key identifies its level);
* country: the natural country value, or ``None`` for the explicit Unknown member
  (rows loaded without a country, ``dim_geography.is_unknown``);
* product: the natural stock code (alphanumeric codes and leading zeros preserved).

Member IDs are deterministic, collision-free strings used for cell identity:
``<level>=<escaped key>`` for real members, ``country=~null`` for the Unknown
member, ``~other`` for the bucket of members omitted by top-N and ``~all`` for the
All member. ``~``, ``=``, ``|`` and ``%`` are percent-escaped inside keys, so no real
key can produce a reserved token.

Every SQL expression in this module is a fixed string; nothing here is built from
user input.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Dict, List, Optional, Tuple

AXES: Tuple[str, str, str] = ("time", "geo", "product")
AXIS_TITLES: Dict[str, str] = {"time": "Time", "geo": "Geography", "product": "Product"}

LEVELS: Dict[str, Tuple[str, ...]] = {
    "time": ("all", "year", "quarter", "month", "day"),
    "geo": ("all", "country"),
    "product": ("all", "product"),
}
LEVEL_TITLES: Dict[str, str] = {
    "all": "All", "year": "Year", "quarter": "Quarter", "month": "Month", "day": "Day",
    "country": "Country", "product": "Product",
}
AXIS_OF_LEVEL: Dict[str, str] = {lv: ax for ax, lvs in LEVELS.items() for lv in lvs if lv != "all"}

ALL_ID = "~all"
OTHER_ID = "~other"
NULL_TOKEN = "~null"

MAX_KEY_LENGTH = 1024

_TIME_PATTERNS = {
    "year": re.compile(r"^\d{4}$"),
    "quarter": re.compile(r"^(\d{4})-Q([1-4])$"),
    "month": re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$"),
    "day": re.compile(r"^(\d{4})-(\d{2})-(\d{2})$"),
}
_MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# Allowlisted member-key expressions over ``dim_date d``.
TIME_SQL: Dict[str, str] = {
    "year": "strftime(d.full_date, '%Y')",
    "quarter": "strftime(d.full_date, '%Y') || '-Q' || CAST(d.quarter AS VARCHAR)",
    "month": "strftime(d.full_date, '%Y-%m')",
    "day": "strftime(d.full_date, '%Y-%m-%d')",
}


def level_index(axis: str, level: str) -> int:
    return LEVELS[axis].index(level)


def finest_level(axis: str) -> str:
    return LEVELS[axis][-1]


def child_level(axis: str, level: str) -> Optional[str]:
    i = level_index(axis, level)
    return LEVELS[axis][i + 1] if i + 1 < len(LEVELS[axis]) else None


def parent_level(axis: str, level: str) -> Optional[str]:
    i = level_index(axis, level)
    return LEVELS[axis][i - 1] if i > 0 else None


# ── Time keys ────────────────────────────────────────────────────────────────

def time_level_of(key: str) -> Optional[str]:
    """Level of a time key, or None if the key is not a valid time member key."""
    if not isinstance(key, str):
        return None
    for level, pattern in _TIME_PATTERNS.items():
        m = pattern.fullmatch(key)
        if not m:
            continue
        if level == "day":
            try:
                date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
        return level
    return None


def time_parent(key: str) -> Optional[str]:
    """Parent key in the calendar hierarchy (None for a year, whose parent is All)."""
    level = time_level_of(key)
    if level == "day":
        return key[:7]
    if level == "month":
        return f"{key[:4]}-Q{(int(key[5:7]) - 1) // 3 + 1}"
    if level == "quarter":
        return key[:4]
    return None


def time_ancestors(key: str) -> List[str]:
    """Ancestors from the year down to the direct parent (excluding All and the key itself)."""
    out: List[str] = []
    parent = time_parent(key)
    while parent is not None:
        out.append(parent)
        parent = time_parent(parent)
    return list(reversed(out))


def time_children(key: str) -> List[str]:
    """Calendar children of a time key (which of them have sales is decided by the data)."""
    level = time_level_of(key)
    if level == "year":
        return [f"{key}-Q{q}" for q in range(1, 5)]
    if level == "quarter":
        y, q = int(key[:4]), int(key[6])
        return [f"{y:04d}-{m:02d}" for m in range((q - 1) * 3 + 1, q * 3 + 1)]
    if level == "month":
        y, m = int(key[:4]), int(key[5:7])
        return [f"{y:04d}-{m:02d}-{d:02d}" for d in range(1, calendar.monthrange(y, m)[1] + 1)]
    return []


def time_start(key: str) -> date:
    level = time_level_of(key)
    y = int(key[:4])
    if level == "year":
        return date(y, 1, 1)
    if level == "quarter":
        return date(y, (int(key[6]) - 1) * 3 + 1, 1)
    if level == "month":
        return date(y, int(key[5:7]), 1)
    return date(y, int(key[5:7]), int(key[8:10]))


def time_sort_key(key: str) -> Tuple[date, int]:
    """Chronological order across mixed levels (a member never coexists with its ancestors)."""
    return time_start(key), level_index("time", time_level_of(key) or "day")


def time_label(key: str) -> str:
    level = time_level_of(key)
    if level == "quarter":
        return f"Q{key[6]} {key[:4]}"
    if level == "month":
        return f"{_MONTH_ABBR[int(key[5:7]) - 1]} {key[:4]}"
    return key


def is_time_ancestor(ancestor: str, key: str) -> bool:
    return ancestor in time_ancestors(key)


# ── Member IDs ───────────────────────────────────────────────────────────────

_ESCAPE = {"%": "%25", "|": "%7C", "=": "%3D", "~": "%7E"}
_UNESCAPE = re.compile(r"%([0-9A-F]{2})")


def escape_key(key: str) -> str:
    out = []
    for ch in key:
        if ch in _ESCAPE:
            out.append(_ESCAPE[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"%{ord(ch):02X}")
        else:
            out.append(ch)
    return "".join(out)


def unescape_key(text: str) -> str:
    return _UNESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)


def member_id(level: str, key: Optional[str]) -> str:
    if level == "all":
        return ALL_ID
    return f"{level}={NULL_TOKEN if key is None else escape_key(key)}"


def parse_member_id(mid: str) -> Tuple[str, Optional[str]]:
    """Inverse of ``member_id`` for real members; ``("all", None)`` / ``("other", None)`` for tokens."""
    if mid == ALL_ID:
        return "all", None
    if mid == OTHER_ID:
        return "other", None
    level, sep, raw = mid.partition("=")
    if not sep or level not in AXIS_OF_LEVEL:
        raise ValueError("malformed member id")
    if raw == NULL_TOKEN:
        return level, None
    if "~" in raw or "|" in raw or "=" in raw:
        raise ValueError("malformed member id")
    return level, unescape_key(raw)


def cell_id(coords: Dict[str, str]) -> str:
    """Deterministic cell identity from semantic coordinates (independent of axis order)."""
    return "|".join(f"{axis}:{coords[axis]}" for axis in AXES)


def validate_member_key(axis: str, level: str, key: Optional[str]) -> Optional[str]:
    """Return an error message if ``key`` is not a well-formed key for ``axis``/``level``."""
    if level not in LEVELS[axis] or level == "all":
        return f"'{level}' is not a member level of the {AXIS_TITLES[axis]} axis."
    if key is None:
        return None if axis == "geo" else f"{AXIS_TITLES[axis]} members cannot be null."
    if not isinstance(key, str) or not key or len(key) > MAX_KEY_LENGTH:
        return f"{AXIS_TITLES[axis]} member keys must be 1-{MAX_KEY_LENGTH} characters."
    if axis == "time" and time_level_of(key) != level:
        return f"'{key}' is not a valid {level} key."
    return None
