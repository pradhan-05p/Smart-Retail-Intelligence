"""
Fast, bounded inspection of an uploaded CSV.

Only the first ``INSPECT_SAMPLE_BYTES`` of the file are read. The result describes
the detected encoding/dialect, the header, a 50-row preview, per-column sample
profiles, a proposed column-role mapping (with ambiguities), the detected
timestamp format and the features the mapping would enable. Blocking structural
problems raise ``InvalidUpload`` with a precise message.
"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import duckdb

from src.config import settings
from src.ingestion.csv_source import (
    SUPPORTED_DELIMITERS,
    _sample_records,
    build_header,
    decode_head,
    line_ending_summary,
    sniff_delimiter,
    sniff_encoding,
)
from src.ingestion.dates import detect_date_format
from src.ingestion.errors import InvalidUpload
from src.ingestion.mapping import suggest_mapping
from src.ingestion.roles import evaluate_capabilities, normalize_header

PREVIEW_ROWS = 50
PREVIEW_CELL_CHARS = 200

NULL_TOKENS = ["", "nan", "null", "none", "na", "n/a", "#n/a", "nat"]
_NULL_SET = set(NULL_TOKENS)

_NUM_DOT = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_NUM_COMMA = re.compile(r"^[+-]?\d{1,3}(\.\d{3})*(,\d+)?$|^[+-]?\d+,\d+$")
_INT = re.compile(r"^[+-]?\d+(\.0+)?$")
_DATE_LIKE = re.compile(r"^\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|^\d{8}$|^\d{4}-\d{2}-\d{2}T")
_PERIOD = re.compile(r"^\d{4}[-/]?(0[1-9]|1[0-2])$")
_LEADING_ZERO = re.compile(r"^0\d+$")
_FLOAT_ARTIFACT = re.compile(r"^\d+\.0+$")
_MONTHS = {m.lower() for m in (
    "January February March April May June July August September October November December "
    "Jan Feb Mar Apr Jun Jul Aug Sep Sept Oct Nov Dec").split()}
_DAYS = {d.lower() for d in (
    "Monday Tuesday Wednesday Thursday Friday Saturday Sunday Mon Tue Tues Wed Thu Thur Thurs Fri Sat Sun").split()}


def _is_null(value: str) -> bool:
    return value.strip().lower() in _NULL_SET


def _profile_column(values: List[str], decimal_separator: str) -> Dict[str, Any]:
    non_null = [v.strip() for v in values if not _is_null(v)]
    n = len(non_null)
    null_tokens = sum(1 for v in values if v.strip() and _is_null(v))
    empty = sum(1 for v in values if not v.strip())
    profile: Dict[str, Any] = {
        "sampled": len(values),
        "non_empty": n,
        "empty": empty,
        "null_tokens": null_tokens,
        "distinct": len(set(non_null)),
        "examples": list(dict.fromkeys(non_null))[:5],
        "max_length": max((len(v) for v in non_null), default=0),
    }
    if n == 0:
        profile.update({"numeric_ratio": 0.0, "integer_ratio": 0.0, "inferred_type": "empty"})
        return profile

    num_re = _NUM_DOT if decimal_separator == "." else _NUM_COMMA
    numeric = [v for v in non_null if num_re.match(v)]
    ints = [v for v in non_null if _INT.match(v)]
    profile["numeric_ratio"] = round(len(numeric) / n, 4)
    profile["integer_ratio"] = round(len(ints) / n, 4)
    profile["comma_decimal_ratio"] = round(sum(1 for v in non_null if _NUM_COMMA.match(v) and "," in v) / n, 4)
    if ints:
        parsed = [int(float(v)) for v in ints[:5000]]
        profile["int_min"], profile["int_max"] = min(parsed), max(parsed)
    profile["leading_zero_values"] = sum(1 for v in non_null if _LEADING_ZERO.match(v))
    profile["float_artifact_values"] = sum(1 for v in non_null if _FLOAT_ARTIFACT.match(v))
    profile["date_like_ratio"] = round(sum(1 for v in non_null if _DATE_LIKE.match(v)) / n, 4)
    profile["period_ratio"] = round(sum(1 for v in non_null if _PERIOD.match(v)) / n, 4)
    profile["month_name_ratio"] = round(sum(1 for v in non_null if v.lower().rstrip(".") in _MONTHS) / n, 4)
    profile["day_name_ratio"] = round(sum(1 for v in non_null if v.lower().rstrip(".") in _DAYS) / n, 4)
    profile["weekday_number_ratio"] = round(
        sum(1 for v in ints if 0 <= int(float(v)) <= 7) / n, 4) if ints else 0.0

    if profile["integer_ratio"] >= 0.9:
        inferred = "integer"
    elif profile["numeric_ratio"] >= 0.9:
        inferred = "decimal"
    elif profile["date_like_ratio"] >= 0.9:
        inferred = "datetime"
    else:
        inferred = "text"
    profile["inferred_type"] = inferred
    return profile


def inspect_file(
    path: Path,
    *,
    encoding: Optional[str] = None,
    delimiter: Optional[str] = None,
    decimal_separator: Optional[str] = None,
) -> Dict[str, Any]:
    size = path.stat().st_size
    if size == 0:
        raise InvalidUpload("The uploaded file is empty (0 bytes).", code="empty_file")

    with open(path, "rb") as fh:
        head = fh.read(settings.INSPECT_SAMPLE_BYTES)
    is_complete = len(head) >= size

    enc = sniff_encoding(head, is_complete, encoding)
    text = decode_head(head, enc, is_complete)
    if not text.strip():
        raise InvalidUpload(
            "The file contains no data (only whitespace or a byte-order mark).", code="empty_file"
        )

    warnings: List[Dict[str, Any]] = []
    if enc.note and not enc.confident:
        warnings.append({"code": "encoding_guess", "message": enc.note})

    if delimiter is not None:
        if delimiter not in SUPPORTED_DELIMITERS:
            raise InvalidUpload(
                "Unsupported delimiter. Use comma, semicolon, tab or pipe.",
                code="unsupported_delimiter",
                details={"supported": list(SUPPORTED_DELIMITERS)},
            )
        delim, scores, delim_detected = delimiter, {}, False
    else:
        delim, scores = sniff_delimiter(text, is_complete)
        delim_detected = True

    records = [r for r in _sample_records(text, delim, is_complete, settings.INSPECT_SAMPLE_ROWS + 1)
               if r and not (len(r) == 1 and not r[0].strip())]
    if not records:
        raise InvalidUpload("No header row could be read from the file.", code="no_header")

    header_raw = records[0]
    if len(header_raw) > settings.CSV_MAX_COLUMNS:
        raise InvalidUpload(
            f"The header has {len(header_raw)} columns; the limit is {settings.CSV_MAX_COLUMNS}.",
            code="too_many_columns",
        )
    names, header_warnings = build_header(header_raw)
    warnings.extend(header_warnings)
    ncols = len(names)

    data_rows = records[1:]
    if not data_rows:
        if is_complete:
            raise InvalidUpload(
                "The file has a header row but no data rows.", code="no_data_rows",
                details={"header": names},
            )
        raise InvalidUpload(
            "No complete data row was found in the first part of the file.", code="malformed_csv",
            hint="Check that quoted fields are closed and that line breaks are standard.",
        )

    if ncols == 1:
        warnings.append({
            "code": "single_column",
            "message": "Only one column was detected. If the file uses another delimiter, choose it explicitly.",
        })

    header_like_data = sum(1 for n in names if _NUM_DOT.match(n) or _DATE_LIKE.match(n))
    if ncols > 1 and header_like_data == ncols:
        warnings.append({
            "code": "header_looks_like_data",
            "message": "Every header cell looks like a number or date. The file may have no header row.",
        })

    aligned: List[List[str]] = []
    mismatched = 0
    for row in data_rows:
        if len(row) == ncols:
            aligned.append(row)
        elif len(row) > ncols and not any(f.strip() for f in row[ncols:]):
            aligned.append(row[:ncols])
        else:
            mismatched += 1
    mismatch_ratio = mismatched / len(data_rows)
    if mismatch_ratio > 0.5:
        typical = max(set(len(r) for r in data_rows), key=[len(r) for r in data_rows].count)
        raise InvalidUpload(
            f"The header has {ncols} columns but most rows have {typical}. "
            "The delimiter or quoting is probably different from what was detected.",
            code="header_mismatch",
            hint="Choose the delimiter explicitly, or check that the first line is the header.",
            details={"header_columns": ncols, "typical_row_columns": typical, "delimiter": delim},
        )
    if mismatched:
        warnings.append({
            "code": "field_count_mismatch",
            "message": f"{mismatched} of {len(data_rows)} sampled rows do not have {ncols} fields; "
                       "such rows will be rejected and reported.",
        })

    # Decimal separator: '.' unless chosen, or suggested for ';'-delimited European exports.
    columns_values = [[row[i] for row in aligned] for i in range(ncols)]
    dot_profiles = [_profile_column(vals, ".") for vals in columns_values]
    suggested_sep: Optional[str] = None
    if delim != ",":
        comma_cols = [p for p in dot_profiles if p.get("comma_decimal_ratio", 0) >= 0.5]
        if comma_cols:
            suggested_sep = ","
    dec = decimal_separator or suggested_sep or "."
    if dec not in (".", ","):
        raise InvalidUpload("Decimal separator must be '.' or ','.", code="invalid_decimal_separator")
    profiles = dot_profiles if dec == "." else [_profile_column(vals, ",") for vals in columns_values]

    # Timestamp plausibility for date-looking columns (DuckDB, same parser as the load).
    date_details: Dict[int, Dict[str, Any]] = {}
    con = duckdb.connect()
    try:
        for idx, prof in enumerate(profiles):
            looks_named = any(tok in normalize_header(names[idx]) for tok in ("date", "time"))
            if prof.get("date_like_ratio", 0) >= 0.5 or (looks_named and prof["non_empty"]):
                det = detect_date_format(columns_values[idx], con=con)
                ratios = det.get("success_ratio") or {}
                prof["date_ratio"] = max(ratios.values()) if ratios else 0.0
                date_details[idx] = det
            else:
                prof["date_ratio"] = 0.0
    finally:
        con.close()

    mapping = suggest_mapping(names, profiles)
    date_col = mapping["suggested"].get("invoice_date")
    date_format = None
    if date_col is not None:
        date_format = date_details.get(names.index(date_col))

    index_mapping = {role: (names.index(col) if col else None) for role, col in mapping["suggested"].items()}
    capabilities = evaluate_capabilities(index_mapping)

    if is_complete:
        estimated_rows = len(data_rows)
    else:
        # Bytes per physical line in the sample (multi-line quoted fields are rare).
        lines_in_sample = max(text.count("\n"), text.count("\r"), 1)
        per_line = len(head) / lines_in_sample
        estimated_rows = max(int(size / per_line) - 1, len(data_rows)) if per_line else None

    preview = [[cell[:PREVIEW_CELL_CHARS] for cell in row] for row in data_rows[:PREVIEW_ROWS]]
    blocking: List[str] = []
    if mapping["unmapped_required"]:
        blocking.append("Some required fields are not mapped.")
    if mapping["ambiguities"]:
        blocking.append("Some roles are ambiguous and need a choice.")
    if date_format and date_format.get("ambiguous"):
        blocking.append("The date format is ambiguous (day-first or month-first).")

    return {
        "inspected_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "file": {"size_bytes": size, "sample_bytes": len(head), "sample_complete": is_complete},
        "encoding": enc.to_dict(),
        "delimiter": {
            "value": delim,
            "label": SUPPORTED_DELIMITERS[delim],
            "detected": delim_detected,
            "scores": {SUPPORTED_DELIMITERS[k]: v for k, v in scores.items()},
        },
        "line_endings": line_ending_summary(text),
        "decimal_separator": {"value": dec, "suggested": suggested_sep, "explicit": decimal_separator is not None},
        "header": {
            "count": ncols,
            "columns": [
                {"index": i, "name": names[i], "original": header_raw[i], "normalized": normalize_header(names[i])}
                for i in range(ncols)
            ],
        },
        "sample": {
            "rows": preview,
            "rows_inspected": len(data_rows),
            "field_count_mismatches": mismatched,
            "estimated_total_rows": estimated_rows,
        },
        "columns": [{"index": i, "name": names[i], **profiles[i]} for i in range(ncols)],
        "mapping": mapping,
        "date_format": date_format,
        "capabilities": capabilities,
        "warnings": warnings,
        "blocking_issues": blocking,
        "null_tokens": NULL_TOKENS,
    }
