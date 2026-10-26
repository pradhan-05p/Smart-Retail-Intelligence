"""
Timestamp format groups and sample-based detection.

Parsing is always performed by DuckDB's ``try_strptime`` (both for detection on a
sample and for the full load), so the detection result is exactly what the load
will do. Formats come from a fixed allowlist; users choose a *group*, never a
free-form format string.

Day-first and month-first formats are ambiguous for dates such as 01/02/2010.
When the sample cannot distinguish them, detection reports ``ambiguous=True``
and the ingest request must state the group explicitly.
"""

from __future__ import annotations

from typing import Dict, List, Optional

import duckdb

ISO_FORMATS = [
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%dT%H:%M:%SZ",
    "%Y-%m-%dT%H:%M:%S.%fZ",
    "%Y-%m-%dT%H:%M:%S%z",
    "%Y-%m-%d %H:%M:%S%z",
    "%Y-%m-%dT%H:%M:%S.%f%z",
    "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%Y%m%d",
]

_DAY_MONTH_TIME = [" %H:%M:%S", " %H:%M", " %I:%M:%S %p", " %I:%M %p", ""]


def _variants(order: str) -> List[str]:
    formats: List[str] = []
    for sep in ("/", "-", "."):
        # Two-digit years first: DuckDB's %Y also accepts "11" (as year 0011) and
        # try_strptime takes the first matching format, whereas %y never matches a
        # four-digit year. %y pivots like POSIX: 69-99 -> 19xx, 00-68 -> 20xx.
        for year in ("%y", "%Y"):
            date_part = f"%d{sep}%m{sep}{year}" if order == "dmy" else f"%m{sep}%d{sep}{year}"
            for time_part in _DAY_MONTH_TIME:
                formats.append(date_part + time_part)
    return formats


DATE_FORMAT_GROUPS: Dict[str, Dict[str, object]] = {
    "iso": {
        "label": "ISO 8601 — YYYY-MM-DD [hh:mm[:ss]] (offsets converted to UTC)",
        "formats": ISO_FORMATS,
    },
    "dmy": {
        "label": "Day first — DD/MM/YYYY [hh:mm[:ss]]",
        "formats": _variants("dmy"),
    },
    "mdy": {
        "label": "Month first — MM/DD/YYYY [hh:mm[:ss]]",
        "formats": _variants("mdy"),
    },
}

MIN_PLAUSIBLE_YEAR = 1900
MAX_PLAUSIBLE_YEAR = 2100


def formats_for(group: str) -> List[str]:
    if group not in DATE_FORMAT_GROUPS:
        raise ValueError(f"Unknown date format group '{group}'.")
    return list(DATE_FORMAT_GROUPS[group]["formats"])  # type: ignore[arg-type]


def detect_date_format(values: List[str], con: Optional[duckdb.DuckDBPyConnection] = None) -> Dict[str, object]:
    """Evaluate each format group on non-empty sample values."""
    sample = [v.strip() for v in values if v is not None and str(v).strip()][:5000]
    result: Dict[str, object] = {
        "group": None,
        "ambiguous": False,
        "candidates": [],
        "sample_size": len(sample),
        "success_ratio": {},
        "unparsed_examples": [],
    }
    if not sample:
        return result

    own = con is None
    con = con or duckdb.connect()
    try:
        con.execute("SET TimeZone='UTC'")
        row = con.execute(
            """
            WITH s AS (SELECT unnest($vals) AS v),
            p AS (
                SELECT v,
                       CAST(try_strptime(v, $iso) AS TIMESTAMP) AS iso_ts,
                       CAST(try_strptime(v, $dmy) AS TIMESTAMP) AS dmy_ts,
                       CAST(try_strptime(v, $mdy) AS TIMESTAMP) AS mdy_ts
                FROM s
            )
            SELECT count(*) FILTER (WHERE iso_ts IS NOT NULL AND year(iso_ts) BETWEEN $miny AND $maxy),
                   count(*) FILTER (WHERE dmy_ts IS NOT NULL AND year(dmy_ts) BETWEEN $miny AND $maxy),
                   count(*) FILTER (WHERE mdy_ts IS NOT NULL AND year(mdy_ts) BETWEEN $miny AND $maxy),
                   count(*) FILTER (WHERE dmy_ts IS NOT NULL AND mdy_ts IS NOT NULL AND dmy_ts <> mdy_ts),
                   count(*)
            FROM p
            """,
            {
                "vals": sample,
                "iso": formats_for("iso"),
                "dmy": formats_for("dmy"),
                "mdy": formats_for("mdy"),
                "miny": MIN_PLAUSIBLE_YEAR,
                "maxy": MAX_PLAUSIBLE_YEAR,
            },
        ).fetchone()
        iso_ok, dmy_ok, mdy_ok, disagree, total = (int(x) for x in row)
        ratios = {
            "iso": round(iso_ok / total, 4),
            "dmy": round(dmy_ok / total, 4),
            "mdy": round(mdy_ok / total, 4),
        }
        result["success_ratio"] = ratios
        best = max(iso_ok, dmy_ok, mdy_ok)
        if best == 0:
            result["unparsed_examples"] = sample[:5]
            return result

        if iso_ok == best:
            result["group"] = "iso"
            result["candidates"] = ["iso"]
        elif dmy_ok == mdy_ok:
            # Equal evidence: either the two readings agree for every value (e.g. 01/01/2010)
            # or they disagree with no value to break the tie. Both need an explicit choice.
            result["ambiguous"] = True
            result["candidates"] = ["dmy", "mdy"]
            result["ambiguous_values"] = disagree
        else:
            result["group"] = "dmy" if dmy_ok > mdy_ok else "mdy"
            result["candidates"] = [result["group"]]

        chosen = result["group"] or "dmy"
        failures = con.execute(
            """
            SELECT v FROM (SELECT unnest($vals) AS v)
            WHERE try_strptime(v, $fmts) IS NULL
               OR year(CAST(try_strptime(v, $fmts) AS TIMESTAMP)) NOT BETWEEN $miny AND $maxy
            LIMIT 5
            """,
            {"vals": sample, "fmts": formats_for(chosen), "miny": MIN_PLAUSIBLE_YEAR, "maxy": MAX_PLAUSIBLE_YEAR},
        ).fetchall()
        result["unparsed_examples"] = [r[0] for r in failures]
        return result
    finally:
        if own:
            con.close()


def group_catalog() -> List[Dict[str, object]]:
    return [
        {"key": key, "label": spec["label"], "example_formats": list(spec["formats"])[:4]}
        for key, spec in DATE_FORMAT_GROUPS.items()
    ]
