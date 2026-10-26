"""
Column-role suggestion (with explicit ambiguity reporting) and validation of
user-supplied mappings.

Suggestions combine the header-name tier (see ``roles``) with a value-plausibility
check on the inspected sample, so a column named "Date" that holds free text is
not proposed as the invoice timestamp. Nothing is assigned when two plausible
columns compete for the same role at the same tier: the user must decide.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.ingestion.errors import InvalidMapping
from src.ingestion.roles import (
    CALENDAR_ROLES,
    REQUIRED_ROLES,
    ROLE_PRIORITY,
    ROLES,
    TIER_CONFIDENCE,
    match_tier,
    normalize_header,
)

PLAUSIBILITY_THRESHOLD = 0.9
# A strong header match tolerates some dirty values (they are rejected and reported
# during the load); weaker matches need cleaner evidence from the sample.
TIER_THRESHOLDS = {1: 0.5, 2: 0.8, 3: 0.9}

_CAL_INT_RANGES = {
    "year": (1900, 2100),
    "quarter": (1, 4),
    "month": (1, 12),
    "day": (1, 31),
    "hour": (0, 23),
}


def is_plausible(role: str, profile: Dict[str, Any], threshold: float = PLAUSIBILITY_THRESHOLD) -> (bool, str):
    """Whether a column's sampled values fit a role. Returns (plausible, evidence)."""
    spec = ROLES[role]
    non_empty = int(profile.get("non_empty", 0))
    if non_empty == 0:
        return (spec.kind in ("identifier", "text"), "column is empty in the sample")
    kind = spec.kind
    if kind in ("identifier", "text"):
        return True, ""
    if kind == "decimal":
        ratio = float(profile.get("numeric_ratio", 0.0))
        return ratio >= threshold, f"{ratio:.0%} of sampled values are numeric"
    if kind == "timestamp":
        ratio = float(profile.get("date_ratio", 0.0))
        return ratio >= threshold, f"{ratio:.0%} of sampled values parse as dates"
    if kind == "calendar_int":
        ratio = float(profile.get("integer_ratio", 0.0))
        lo, hi = _CAL_INT_RANGES.get(role, (None, None))
        vmin, vmax = profile.get("int_min"), profile.get("int_max")
        in_range = vmin is not None and vmax is not None and lo is not None and lo <= vmin and vmax <= hi
        ok = ratio >= threshold and in_range
        return ok, f"{ratio:.0%} integers, range {vmin}-{vmax} (expected {lo}-{hi})"
    if kind == "calendar_name":
        if role == "month_name":
            ratio = float(profile.get("month_name_ratio", 0.0))
            return ratio >= threshold, f"{ratio:.0%} month names"
        ratio = max(float(profile.get("day_name_ratio", 0.0)), float(profile.get("weekday_number_ratio", 0.0)))
        return ratio >= threshold, f"{ratio:.0%} weekday names/numbers"
    if kind == "calendar_period":
        ratio = float(profile.get("period_ratio", 0.0))
        return ratio >= threshold, f"{ratio:.0%} YYYY-MM values"
    return True, ""


def suggest_mapping(columns: List[str], profiles: List[Dict[str, Any]]) -> Dict[str, Any]:
    normalized = [normalize_header(c) for c in columns]
    candidates: Dict[str, List[Dict[str, Any]]] = {role: [] for role in ROLE_PRIORITY}
    for role in ROLE_PRIORITY:
        spec = ROLES[role]
        for idx, norm in enumerate(normalized):
            tier = match_tier(spec, norm)
            if tier is None:
                continue
            plausible, why = is_plausible(role, profiles[idx], TIER_THRESHOLDS[tier])
            candidates[role].append({"index": idx, "column": columns[idx], "tier": tier,
                                     "plausible": plausible, "evidence": why})

    assigned: Dict[str, Optional[int]] = {role: None for role in ROLE_PRIORITY}
    details: Dict[str, Dict[str, Any]] = {}
    ambiguities: List[Dict[str, Any]] = []
    used: set = set()

    for tier in (1, 2, 3):
        for role in ROLE_PRIORITY:
            if assigned[role] is not None or role in details and details[role].get("status") == "ambiguous":
                continue
            options = [c for c in candidates[role] if c["tier"] == tier and c["plausible"] and c["index"] not in used]
            if not options:
                continue
            if len(options) == 1:
                choice = options[0]
                assigned[role] = choice["index"]
                used.add(choice["index"])
                details[role] = {
                    "column": choice["column"],
                    "status": "suggested" if tier < 3 else "needs_confirmation",
                    "confidence": TIER_CONFIDENCE[tier],
                    "tier": tier,
                    "evidence": choice["evidence"],
                }
            else:
                details[role] = {
                    "column": None,
                    "status": "ambiguous",
                    "confidence": 0.0,
                    "tier": tier,
                    "options": [o["column"] for o in options],
                }
                ambiguities.append({
                    "role": role,
                    "label": ROLES[role].label,
                    "options": [o["column"] for o in options],
                    "message": f"Several columns could be '{ROLES[role].label}': "
                               + ", ".join(repr(o["column"]) for o in options) + ". Choose one.",
                })

    # Record name matches that were rejected because their values did not fit the role.
    implausible: List[Dict[str, Any]] = []
    for role in ROLE_PRIORITY:
        for cand in candidates[role]:
            if not cand["plausible"] and cand["tier"] <= 2 and assigned[role] != cand["index"]:
                implausible.append({
                    "role": role,
                    "column": cand["column"],
                    "message": f"Column '{cand['column']}' is named like '{ROLES[role].label}' but "
                               f"its values do not fit ({cand['evidence']}).",
                })

    for role in ROLE_PRIORITY:
        if role not in details:
            details[role] = {"column": None, "status": "unmapped", "confidence": 0.0}

    suggested = {role: (columns[idx] if idx is not None else None) for role, idx in assigned.items()}
    unmapped_required = [r for r in REQUIRED_ROLES if assigned.get(r) is None]
    if assigned.get("unit_price") is None and assigned.get("revenue") is None:
        unmapped_required.append("unit_price|revenue")
    needs_confirmation = any(d.get("status") in ("ambiguous", "needs_confirmation") for d in details.values())
    return {
        "suggested": suggested,
        "details": details,
        "ambiguities": ambiguities,
        "implausible_name_matches": implausible,
        "unmapped_required": unmapped_required,
        "requires_confirmation": bool(needs_confirmation or unmapped_required),
    }


def validate_mapping(columns: List[str], mapping: Dict[str, Optional[str]]) -> Dict[str, Optional[int]]:
    """Validate a user mapping {role: header name | None} -> {role: column index | None}."""
    if not isinstance(mapping, dict):
        raise InvalidMapping("Mapping must be an object of role -> column name.")
    unknown = [r for r in mapping if r not in ROLES]
    if unknown:
        raise InvalidMapping(
            "Unknown role(s) in mapping: " + ", ".join(sorted(map(str, unknown))) + ".",
            details={"known_roles": list(ROLES)},
        )
    index_of = {name: i for i, name in enumerate(columns)}
    result: Dict[str, Optional[int]] = {role: None for role in ROLES}
    used: Dict[int, str] = {}
    for role, column in mapping.items():
        if column in (None, ""):
            continue
        if not isinstance(column, str) or column not in index_of:
            raise InvalidMapping(
                f"Role '{role}' refers to column {column!r}, which is not in the file header.",
                details={"role": role, "columns": columns},
            )
        idx = index_of[column]
        if idx in used:
            raise InvalidMapping(
                f"Column '{column}' is mapped to both '{used[idx]}' and '{role}'. Each column can fill one role.",
                details={"column": column},
            )
        used[idx] = role
        result[role] = idx

    missing = [ROLES[r].label for r in REQUIRED_ROLES if result.get(r) is None]
    if result.get("unit_price") is None and result.get("revenue") is None:
        missing.append("Unit price or Line revenue")
    if missing:
        raise InvalidMapping(
            "The retail transaction warehouse needs these fields mapped: " + ", ".join(missing) + ".",
            code="missing_required_roles",
            hint="Map the columns explicitly. Files without these fields cannot be loaded as retail "
                 "transaction lines; nothing will be invented to fill them.",
            details={"missing": missing},
        )
    return result


def mapping_by_name(columns: List[str], mapping: Dict[str, Optional[int]]) -> Dict[str, Optional[str]]:
    return {role: (columns[idx] if idx is not None else None) for role, idx in mapping.items()}


def calendar_roles_mapped(mapping: Dict[str, Optional[int]]) -> List[str]:
    return [r for r in CALENDAR_ROLES if mapping.get(r) is not None]
