"""
Ingestion pipeline: raw CSV -> validated -> (optionally) cleaned -> DuckDB star schema.

Every source record ends in exactly one outcome, recorded in ``audit_row_outcome``:

    rejected  the record cannot be represented as a transaction line (structural or
              type problem). Exactly one *primary* reason is assigned, using the
              fixed priority in ``REJECTION_RULES`` (mutually exclusive counts).
    excluded  the record is valid but removed by an explicitly enabled cleaning rule.
              Rules run in a fixed order; a record is attributed to the first rule
              that removes it (mutually exclusive counts).
    loaded    the record is a row of ``fact_sales``.

Quality *warnings* (cancellations, non-positive values, missing customers, duplicate
lines, revenue/calendar disagreements, ...) are overlapping flags on accepted
records; a record may carry several, so they are never summed.

Staging tables live in a separate attached DuckDB file that is deleted after the
build, so the published warehouse contains only the star schema and audit tables.
All user-controlled values reach SQL as bound parameters; SQL identifiers are
generated (c0, c1, ...) and never derived from file content.
"""

from __future__ import annotations

import datetime as _dt
import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import duckdb
import pandas as pd

from src.config import settings
from src.ingestion.csv_source import SUPPORTED_DELIMITERS, SUPPORTED_ENCODINGS, CsvRecordReader, build_header
from src.ingestion.dates import MAX_PLAUSIBLE_YEAR, MIN_PLAUSIBLE_YEAR, formats_for
from src.ingestion.errors import IngestionCancelled, InvalidUpload, VerificationFailed
from src.ingestion.roles import CALENDAR_ROLES, ROLES, evaluate_capabilities, normalize_header

logger = logging.getLogger("sri.ingestion.pipeline")

PIPELINE_VERSION = "ingestion-2.0"
WAREHOUSE_SCHEMA_VERSION = 1
SAMPLES_PER_CODE = 20

WHITESPACE = " \t\r\n\u00a0\u200b\ufeff"

# Canonical non-merchandise stock codes (postage, fees, manual adjustments, tests).
SERVICE_CODES = [
    "POST", "DOT", "M", "D", "S", "B", "C2", "CRUK", "PADS", "MANUAL", "ADJUST", "ADJUST2",
    "BANK CHARGES", "AMAZONFEE", "AMAZON FEE", "TEST001", "TEST002",
]
SERVICE_CODE_PREFIXES = ["GIFT_"]

REJECTION_RULES: List[Tuple[str, str, str]] = [
    ("field_count_mismatch", "Wrong number of fields",
     "The record does not have the same number of fields as the header, so its values cannot be aligned to columns."),
    ("invalid_encoding", "Undecodable characters",
     "The record contains bytes that are not valid in the file encoding (shown as U+FFFD) or NUL bytes."),
    ("missing_invoice_no", "Missing invoice number", "The invoice/transaction number is empty."),
    ("missing_stock_code", "Missing product code", "The product code / SKU is empty."),
    ("missing_invoice_date", "Missing invoice date", "The invoice date/time is empty."),
    ("invalid_invoice_date", "Invalid invoice date",
     f"The invoice date does not match the selected format or lies outside {MIN_PLAUSIBLE_YEAR}-{MAX_PLAUSIBLE_YEAR}."),
    ("missing_quantity", "Missing quantity", "The quantity is empty."),
    ("invalid_quantity", "Invalid quantity", "The quantity is not a number (or exceeds DECIMAL(18,4))."),
    ("missing_unit_price", "Missing unit price", "The unit price is empty."),
    ("invalid_unit_price", "Invalid unit price", "The unit price is not a number (or exceeds DECIMAL(18,6))."),
    ("missing_revenue", "Missing line revenue", "The supplied line revenue (used because no unit price is mapped) is empty."),
    ("invalid_revenue", "Invalid line revenue", "The supplied line revenue is not a number."),
    ("revenue_out_of_range", "Line revenue out of range",
     "quantity x unit price exceeds the DECIMAL(18,6) range of the warehouse."),
]

CLEANING_RULES: List[Tuple[str, str, str]] = [
    ("remove_missing_customer_id", "Remove lines without a customer ID",
     "Customer-level analysis needs a real customer; applies only when a customer ID column is mapped."),
    ("remove_missing_description", "Remove lines without a description",
     "Applies only when a description column is mapped."),
    ("remove_cancellations", "Remove cancellation invoices", "Invoice numbers starting with 'C' (case-insensitive)."),
    ("remove_non_positive_quantity", "Remove quantity <= 0", "Returns, write-offs and test lines."),
    ("remove_non_positive_unit_price", "Remove unit price <= 0",
     "Free items, price corrections and bad-debt adjustments; applies only when a unit price is mapped."),
    ("remove_duplicate_lines", "Remove duplicate lines",
     "Lines identical to an earlier line on every mapped canonical field; the first occurrence is kept."),
]
SERVICE_RULE = ("remove_service_codes", "Remove non-merchandise service codes",
                "Stock codes such as POST, DOT, M, BANK CHARGES, AMAZONFEE and GIFT_* vouchers.")

WARNING_DEFS: List[Tuple[str, str, str]] = [
    ("cancellation", "Cancellation invoices", "Invoice number starts with 'C'."),
    ("non_positive_quantity", "Quantity <= 0", "Zero or negative quantity."),
    ("non_positive_unit_price", "Unit price <= 0", "Zero or negative unit price."),
    ("missing_customer_id", "Missing customer ID", "Loaded against the Unknown customer member; no identity is invented."),
    ("missing_description", "Missing description", "No line description supplied."),
    ("missing_country", "Missing country", "Loaded against the Unknown geography member."),
    ("duplicate_line", "Duplicate lines", "Identical to an earlier accepted line on every mapped canonical field."),
    ("service_code", "Non-merchandise service codes", "Postage, fees, adjustments and similar stock codes."),
    ("non_integer_quantity", "Fractional quantities", "Quantity has a fractional part."),
    ("quantity_rounded", "Quantity rounded", "Quantity had more than 4 decimal places and was rounded."),
    ("unit_price_rounded", "Unit price rounded", "Unit price had more than 6 decimal places and was rounded."),
    ("revenue_mismatch", "Supplied revenue disagrees",
     "Supplied line revenue differs from quantity x unit price by more than the tolerance."),
    ("invalid_supplied_revenue", "Supplied revenue not numeric",
     "The supplied revenue could not be parsed; quantity x unit price was used."),
    ("calendar_mismatch", "Calendar attributes disagree",
     "A supplied year/month/quarter/day/weekday/hour value differs from the parsed timestamp."),
]

STAGES = ["queued", "parsing", "validating", "cleaning", "profiling", "building_warehouse", "verifying", "publishing"]
STAGE_SPAN = {
    "parsing": (0.02, 0.60), "validating": (0.60, 0.70), "cleaning": (0.70, 0.74), "profiling": (0.74, 0.84),
    "building_warehouse": (0.84, 0.94), "verifying": (0.94, 0.99), "publishing": (0.99, 1.0),
}

_MEMORY_LIMIT_RE = re.compile(r"^\d+(\.\d+)?\s*(B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)$", re.IGNORECASE)


@dataclass
class IngestConfig:
    columns: List[str]
    mapping: Dict[str, Optional[int]]
    encoding: str
    codec: str
    delimiter: str
    decimal_separator: str = "."
    date_format_group: str = "iso"
    apply_cleaning: bool = False
    exclude_service_codes: bool = False
    null_tokens: List[str] = field(default_factory=list)
    revenue_tolerance: float = 0.01
    service_codes: List[str] = field(default_factory=lambda: list(SERVICE_CODES))
    service_code_prefixes: List[str] = field(default_factory=lambda: list(SERVICE_CODE_PREFIXES))

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["mapping_by_name"] = {
            role: (self.columns[idx] if idx is not None else None) for role, idx in self.mapping.items()
        }
        data["date_formats"] = formats_for(self.date_format_group)
        data["cleaning_rules"] = [code for code, _, _ in CLEANING_RULES] if self.apply_cleaning else []
        if self.exclude_service_codes:
            data["cleaning_rules"].append(SERVICE_RULE[0])
        data["pipeline_version"] = PIPELINE_VERSION
        data["warehouse_schema_version"] = WAREHOUSE_SCHEMA_VERSION
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "IngestConfig":
        keys = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in keys})


ProgressFn = Callable[..., None]


def _iso(value: Any) -> Any:
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value.to_integral() else format(value, "f")
    return value


def _sql_str(value: str) -> str:
    """Quote a server-controlled string literal (paths/settings only — never user data)."""
    return "'" + str(value).replace("'", "''") + "'"


class IngestionPipeline:
    def __init__(
        self,
        *,
        dataset_id: str,
        version: int,
        source_path: Path,
        source_sha256: str,
        build_path: Path,
        staging_path: Path,
        temp_dir: Path,
        config: IngestConfig,
        report: Optional[ProgressFn] = None,
        cancel_event: Optional[threading.Event] = None,
        connection_holder: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.dataset_id = dataset_id
        self.version = version
        self.source_path = source_path
        self.source_sha256 = source_sha256
        self.build_path = build_path
        self.staging_path = staging_path
        self.temp_dir = temp_dir
        self.cfg = config
        self._report = report or (lambda *a, **k: None)
        self.cancel_event = cancel_event or threading.Event()
        self.connection_holder = connection_holder if connection_holder is not None else {}
        self.con: Optional[duckdb.DuckDBPyConnection] = None
        self.timings: Dict[str, float] = {}
        self.ncols = len(config.columns)
        self.m = {role: config.mapping.get(role) for role in ROLES}
        self.params: Dict[str, Any] = {
            "null_tokens": list(config.null_tokens),
            "ws": WHITESPACE,
            "date_formats": formats_for(config.date_format_group),
            "min_year": MIN_PLAUSIBLE_YEAR,
            "max_year": MAX_PLAUSIBLE_YEAR,
        }
        self.reader_stats: Dict[str, int] = {}
        self.trailing_fields_trimmed = 0

    # ── helpers ─────────────────────────────────────────────────────────────

    def has(self, role: str) -> bool:
        return self.m.get(role) is not None

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise IngestionCancelled("The load was cancelled.")

    def _progress(self, stage: str, within: float = 0.0, **info: Any) -> None:
        lo, hi = STAGE_SPAN.get(stage, (0.0, 0.0))
        fraction = lo + (hi - lo) * max(0.0, min(within, 1.0))
        self._report(stage=stage, fraction=round(fraction, 4), **info)

    def _exec(self, sql: str, params: Optional[Dict[str, Any]] = None):
        self._check_cancel()
        try:
            if params is None:
                return self.con.execute(sql)
            used = {k: v for k, v in params.items() if f"${k}" in sql}
            return self.con.execute(sql, used) if used else self.con.execute(sql)
        except duckdb.InterruptException as exc:
            raise IngestionCancelled("The load was cancelled.") from exc

    def _one(self, sql: str, params: Optional[Dict[str, Any]] = None):
        return self._exec(sql, self.params if params is None else params).fetchone()

    def _all(self, sql: str, params: Optional[Dict[str, Any]] = None):
        return self._exec(sql, self.params if params is None else params).fetchall()

    def _norm(self, role: str) -> str:
        idx = self.m.get(role)
        if idx is None:
            return "CAST(NULL AS VARCHAR)"
        return f"CASE WHEN list_contains($null_tokens, lower(trim(c{idx}, $ws))) THEN NULL ELSE trim(c{idx}, $ws) END"

    def _num(self, expr: str) -> str:
        if self.cfg.decimal_separator == ",":
            return f"replace(replace({expr}, '.', ''), ',', '.')"
        return expr

    # ── public entry point ──────────────────────────────────────────────────

    def run(self) -> Dict[str, Any]:
        started = time.time()
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect(str(self.build_path))
        self.connection_holder["connection"] = self.con
        try:
            self._configure()
            t = time.time(); self._stage_parse(); self.timings["parse_s"] = round(time.time() - t, 3)
            t = time.time(); self._stage_validate(); self.timings["validate_s"] = round(time.time() - t, 3)
            t = time.time(); self._stage_clean(); self.timings["clean_s"] = round(time.time() - t, 3)
            t = time.time(); analysis = self._stage_profile(); self.timings["profile_s"] = round(time.time() - t, 3)
            if analysis["counts"]["rows_loaded"] == 0:
                analysis["timings"] = dict(self.timings)
                raise _NothingToLoad(analysis)
            t = time.time(); self._stage_warehouse(); self.timings["warehouse_s"] = round(time.time() - t, 3)
            t = time.time(); verification, wh_profile, tables = self._stage_verify(analysis)
            self.timings["verify_s"] = round(time.time() - t, 3)
            analysis["profiles"]["warehouse"] = wh_profile
            analysis["verification"] = verification
            analysis["warehouse"] = tables
            self._finalize(analysis)
            self.timings["total_s"] = round(time.time() - started, 3)
            analysis["timings"] = dict(self.timings)
            return analysis
        finally:
            self.connection_holder.pop("connection", None)
            try:
                self.con.close()
            except Exception:
                pass
            self.con = None
            for leftover in (self.staging_path, Path(str(self.staging_path) + ".wal")):
                try:
                    leftover.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    pass

    def _configure(self) -> None:
        limit = settings.DUCKDB_MEMORY_LIMIT.strip()
        if _MEMORY_LIMIT_RE.match(limit):
            self.con.execute(f"SET memory_limit = {_sql_str(limit)}")
        else:
            logger.warning("Ignoring malformed DUCKDB_MEMORY_LIMIT %r (expected e.g. '2GB'); "
                           "DuckDB's default limit applies to this load.", limit)
        self.con.execute(f"SET threads = {int(settings.DUCKDB_THREADS)}")
        self.con.execute(f"SET temp_directory = {_sql_str(self.temp_dir.as_posix())}")
        self.con.execute("SET preserve_insertion_order = false")
        self.con.execute("SET TimeZone = 'UTC'")
        self.con.execute(f"ATTACH {_sql_str(self.staging_path.as_posix())} AS stg")

    # ── stage 1: parse ──────────────────────────────────────────────────────

    def _stage_parse(self) -> None:
        cols = [f"c{i}" for i in range(self.ncols)]
        self._exec(
            "CREATE TABLE stg.raw (record_no BIGINT, line_no BIGINT, enc_error BOOLEAN, "
            + ", ".join(f"{c} VARCHAR" for c in cols) + ")"
        )
        self._exec(
            "CREATE TABLE stg.malformed (record_no BIGINT, line_no BIGINT, reason VARCHAR, "
            "field_count INTEGER, raw_values VARCHAR)"
        )
        size = max(self.source_path.stat().st_size, 1)
        chunk_rows = max(1000, settings.INGEST_CHUNK_ROWS)
        rows: List[List[str]] = []
        recnos: List[int] = []
        lines: List[int] = []
        bads: List[bool] = []
        malformed: List[Tuple[int, int, str, int, str]] = []
        frame_cols = ["record_no", "line_no", "enc_error"] + cols

        def flush_rows() -> None:
            if not rows:
                return
            frame = pd.DataFrame(rows, columns=cols, dtype=object)
            frame.insert(0, "enc_error", pd.Series(bads, dtype=bool))
            frame.insert(0, "line_no", pd.Series(lines, dtype="int64"))
            frame.insert(0, "record_no", pd.Series(recnos, dtype="int64"))
            self.con.register("chunk_frame", frame[frame_cols])
            try:
                self._exec("INSERT INTO stg.raw SELECT * FROM chunk_frame")
            finally:
                self.con.unregister("chunk_frame")
            rows.clear(); recnos.clear(); lines.clear(); bads.clear()

        def flush_malformed() -> None:
            if not malformed:
                return
            frame = pd.DataFrame(malformed, columns=["record_no", "line_no", "reason", "field_count", "raw_values"])
            self.con.register("malformed_frame", frame)
            try:
                self._exec("INSERT INTO stg.malformed SELECT * FROM malformed_frame")
            finally:
                self.con.unregister("malformed_frame")
            malformed.clear()

        with CsvRecordReader(self.source_path, self.cfg.codec, self.cfg.delimiter) as reader:
            records = reader.records()
            try:
                _, _, header, _ = next(records)
            except StopIteration as exc:
                raise InvalidUpload("The file has no header row.", code="no_header") from exc
            names, _ = build_header(header)
            if names != self.cfg.columns:
                raise InvalidUpload(
                    "The header read with the selected encoding/delimiter differs from the inspected header.",
                    code="header_changed",
                    hint="Re-inspect the file with the same encoding and delimiter before loading.",
                )
            processed = 0
            for reader_no, start_line, fields, bad in records:
                record_no = reader_no - 1
                n = len(fields)
                if n != self.ncols:
                    if n > self.ncols and not any(f.strip() for f in fields[self.ncols:]):
                        fields = fields[: self.ncols]
                        self.trailing_fields_trimmed += 1
                    else:
                        malformed.append((record_no, start_line, "field_count_mismatch", n, _compact_json(fields)))
                        if len(malformed) >= chunk_rows:
                            flush_malformed()
                        continue
                rows.append(fields)
                recnos.append(record_no)
                lines.append(start_line)
                bads.append(bad)
                processed += 1
                if len(rows) >= chunk_rows:
                    flush_rows()
                    self._progress("parsing", reader.bytes_read / size, rows_read=record_no,
                                   bytes_read=reader.bytes_read, bytes_total=size)
                elif processed % 5000 == 0:
                    self._check_cancel()
            flush_rows()
            flush_malformed()
            st = reader.stats
            self.reader_stats = {
                "data_records": max(st.records - 1, 0),
                "blank_lines_skipped": st.blank_lines,
                "physical_lines": st.lines,
                "nul_bytes_replaced": st.nul_bytes_replaced,
                "records_with_replacement_chars": st.records_with_replacement_chars,
                "trailing_empty_fields_trimmed": self.trailing_fields_trimmed,
            }
        self._progress("parsing", 1.0, rows_read=self.reader_stats["data_records"], bytes_read=size, bytes_total=size)

    # ── stage 2: validate ───────────────────────────────────────────────────

    def _stage_validate(self) -> None:
        self._progress("validating", 0.0)
        price_mapped = self.has("unit_price")
        revenue_mapped = self.has("revenue")
        cal_exprs = ",\n".join(f"{self._norm(r)} AS cal_{r}" for r in CALENDAR_ROLES if self.has(r))
        cal_select = ("," + cal_exprs) if cal_exprs else ""
        if price_mapped:
            revenue_expr = ("TRY_CAST(CAST(quantity AS DECIMAL(38,4)) * CAST(unit_price AS DECIMAL(38,6)) "
                            "AS DECIMAL(18,6))")
            price_checks = ("WHEN price_txt IS NULL THEN 'missing_unit_price' "
                            "WHEN unit_price IS NULL THEN 'invalid_unit_price'")
        else:
            if not revenue_mapped:
                raise InvalidUpload("Either a unit price or a line revenue column must be mapped.",
                                    code="missing_required_roles")
            revenue_expr = "supplied_revenue"
            price_checks = ("WHEN revenue_txt IS NULL THEN 'missing_revenue' "
                            "WHEN supplied_revenue IS NULL THEN 'invalid_revenue'")
        sql = f"""
        CREATE TABLE stg.valid AS
        WITH n AS (
            SELECT record_no, line_no, enc_error,
                   {self._norm('invoice_no')} AS invoice_no,
                   {self._norm('stock_code')} AS stock_code,
                   {self._norm('description')} AS description,
                   {self._norm('quantity')} AS quantity_txt,
                   {self._norm('invoice_date')} AS date_txt,
                   {self._norm('unit_price')} AS price_txt,
                   {self._norm('customer_id')} AS customer_txt,
                   {self._norm('country')} AS country,
                   {self._norm('category')} AS category,
                   {self._norm('revenue')} AS revenue_txt
                   {cal_select}
            FROM stg.raw
        ),
        t AS (
            SELECT n.*,
                   regexp_replace(customer_txt, '^([0-9]+)\\.0+$', '\\1') AS customer_id,
                   TRY_CAST({self._num('quantity_txt')} AS DECIMAL(18,4)) AS quantity,
                   TRY_CAST({self._num('price_txt')} AS DECIMAL(18,6)) AS unit_price,
                   TRY_CAST({self._num('revenue_txt')} AS DECIMAL(18,6)) AS supplied_revenue,
                   TRY_CAST({self._num('quantity_txt')} AS DECIMAL(38,10)) AS quantity_exact,
                   TRY_CAST({self._num('price_txt')} AS DECIMAL(38,10)) AS price_exact,
                   CAST(try_strptime(date_txt, $date_formats) AS TIMESTAMP) AS ts_parsed
            FROM n
        ),
        v AS (
            SELECT t.*,
                   CASE WHEN ts_parsed IS NOT NULL AND year(ts_parsed) BETWEEN $min_year AND $max_year
                        THEN ts_parsed END AS invoice_ts,
                   {revenue_expr} AS revenue
            FROM t
        )
        SELECT v.*,
               CASE
                   WHEN enc_error THEN 'invalid_encoding'
                   WHEN invoice_no IS NULL THEN 'missing_invoice_no'
                   WHEN stock_code IS NULL THEN 'missing_stock_code'
                   WHEN date_txt IS NULL THEN 'missing_invoice_date'
                   WHEN invoice_ts IS NULL THEN 'invalid_invoice_date'
                   WHEN quantity_txt IS NULL THEN 'missing_quantity'
                   WHEN quantity IS NULL THEN 'invalid_quantity'
                   {price_checks}
                   WHEN revenue IS NULL THEN 'revenue_out_of_range'
                   ELSE NULL
               END AS reject_reason
        FROM v
        """
        self._exec(sql, self.params)
        self._progress("validating", 1.0)

    # ── stage 3: flags, duplicates and cleaning rules ───────────────────────

    def _service_expr(self, col: str) -> str:
        # Codes are bound as a parameter; prefixes are server-side constants rendered as quoted literals.
        prefixes = " OR ".join(
            f"starts_with(upper({col}), {_sql_str(p.upper())})" for p in self.cfg.service_code_prefixes
        )
        return f"(list_contains($service_codes, upper({col}))" + (f" OR {prefixes})" if prefixes else ")")

    def _stage_clean(self) -> None:
        self._progress("cleaning", 0.0)
        dedup_keys = ["invoice_no", "stock_code", "description", "quantity", "invoice_ts", "unit_price",
                      "customer_id", "country"]
        if not self.has("unit_price"):
            dedup_keys.append("supplied_revenue")
        partition = ", ".join(dedup_keys)

        def rule_cases(apply_project: bool, apply_services: bool) -> str:
            lit = lambda flag: "TRUE" if flag else "FALSE"  # noqa: E731 - generated constants only
            return f"""
                CASE
                    WHEN reject_reason IS NOT NULL THEN NULL
                    WHEN {lit(apply_project and self.has('customer_id'))} AND customer_id IS NULL
                        THEN 'remove_missing_customer_id'
                    WHEN {lit(apply_project and self.has('description'))} AND description IS NULL
                        THEN 'remove_missing_description'
                    WHEN {lit(apply_project)} AND is_cancellation THEN 'remove_cancellations'
                    WHEN {lit(apply_project)} AND quantity <= 0 THEN 'remove_non_positive_quantity'
                    WHEN {lit(apply_project and self.has('unit_price'))} AND unit_price <= 0
                        THEN 'remove_non_positive_unit_price'
                    WHEN {lit(apply_project)} AND dup_rank > 1 THEN 'remove_duplicate_lines'
                    WHEN {lit(apply_services)} AND is_service_code THEN 'remove_service_codes'
                    ELSE NULL
                END"""

        sql = f"""
        CREATE TABLE stg.final AS
        WITH a AS (
            SELECT s.*,
                   coalesce(upper(invoice_no) LIKE 'C%', FALSE) AS is_cancellation,
                   coalesce({self._service_expr('stock_code')}, FALSE) AS is_service_code,
                   CASE WHEN reject_reason IS NULL THEN
                        ROW_NUMBER() OVER (PARTITION BY (reject_reason IS NULL), {partition} ORDER BY record_no)
                   END AS dup_rank
            FROM stg.valid s
        )
        SELECT a.*,
               {rule_cases(True, self.cfg.exclude_service_codes)} AS preview_rule,
               {rule_cases(self.cfg.apply_cleaning, self.cfg.exclude_service_codes)} AS exclusion_rule
        FROM a
        """
        params = dict(self.params)
        params["service_codes"] = [c.upper() for c in self.cfg.service_codes]
        self._exec(sql, params)
        self._exec("CREATE VIEW stg.loaded AS SELECT * FROM stg.final "
                   "WHERE reject_reason IS NULL AND exclusion_rule IS NULL")
        self._progress("cleaning", 1.0)

    # ── stage 4: profiles, rejection/warning/cleaning accounting ────────────

    def _stage_profile(self) -> Dict[str, Any]:
        self._progress("profiling", 0.0)
        p = self.params
        raw_rows, malformed_rows = self._one(
            "SELECT (SELECT count(*) FROM stg.raw), (SELECT count(*) FROM stg.malformed)", {})
        records_read = int(raw_rows) + int(malformed_rows)
        if records_read != self.reader_stats.get("data_records"):
            raise VerificationFailed("Staged record count does not match the number of records parsed.")

        # Mutually exclusive outcome counts.
        rejected_rows = {r[0]: int(r[1]) for r in self._all(
            "SELECT reason, count(*) FROM ("
            " SELECT reject_reason AS reason FROM stg.final WHERE reject_reason IS NOT NULL"
            " UNION ALL SELECT reason FROM stg.malformed) GROUP BY reason", {})}
        excluded_rows = {r[0]: int(r[1]) for r in self._all(
            "SELECT exclusion_rule, count(*) FROM stg.final WHERE exclusion_rule IS NOT NULL GROUP BY 1", {})}
        preview_rows = {r[0]: int(r[1]) for r in self._all(
            "SELECT preview_rule, count(*) FROM stg.final WHERE preview_rule IS NOT NULL GROUP BY 1", {})}
        rows_rejected = sum(rejected_rows.values())
        rows_excluded = sum(excluded_rows.values())
        rows_validated = records_read - rows_rejected
        rows_loaded = int(self._one("SELECT count(*) FROM stg.loaded", {})[0])
        if rows_validated - rows_excluded != rows_loaded:
            raise VerificationFailed("Outcome counts do not reconcile (validated - excluded != loaded).")

        rejections = []
        for code, label, desc in REJECTION_RULES:
            if rejected_rows.get(code):
                rejections.append({"code": code, "label": label, "count": rejected_rows[code], "description": desc})

        # Overlapping per-check failure counts (a record can fail several checks).
        checks = self._one(f"""
            SELECT count(*) FILTER (WHERE enc_error),
                   count(*) FILTER (WHERE invoice_no IS NULL),
                   count(*) FILTER (WHERE stock_code IS NULL),
                   count(*) FILTER (WHERE date_txt IS NULL),
                   count(*) FILTER (WHERE date_txt IS NOT NULL AND invoice_ts IS NULL),
                   count(*) FILTER (WHERE quantity_txt IS NULL),
                   count(*) FILTER (WHERE quantity_txt IS NOT NULL AND quantity IS NULL),
                   count(*) FILTER (WHERE price_txt IS NULL AND {self._lit(self.has('unit_price'))}),
                   count(*) FILTER (WHERE price_txt IS NOT NULL AND unit_price IS NULL),
                   count(*) FILTER (WHERE revenue_txt IS NOT NULL AND supplied_revenue IS NULL)
            FROM stg.final""", {})
        check_names = ["invalid_encoding", "missing_invoice_no", "missing_stock_code", "missing_invoice_date",
                       "invalid_invoice_date", "missing_quantity", "invalid_quantity", "missing_unit_price",
                       "invalid_unit_price", "unparseable_revenue"]
        rejection_checks = {name: int(val) for name, val in zip(check_names, checks)}
        rejection_checks["field_count_mismatch"] = int(malformed_rows)

        self._progress("profiling", 0.3)
        warnings = self._warnings()
        calendar_checks = self._calendar_checks()
        revenue_check = self._revenue_check()
        if calendar_checks:
            mism = int(self._one(
                "SELECT count(*) FROM stg.final WHERE reject_reason IS NULL AND (" +
                " OR ".join(f"NOT coalesce({c['_match_sql']}, TRUE)" for c in calendar_checks) + ")",
                p)[0])
            for item in warnings:
                if item["code"] == "calendar_mismatch":
                    item["count"] = mism
        for c in calendar_checks:
            c.pop("_match_sql", None)

        self._progress("profiling", 0.6)
        profiles = {
            "raw": self._raw_profile(records_read, int(malformed_rows)),
            "validated": self._stage_profile_sql("validated", "reject_reason IS NULL"),
            "cleaned": self._stage_profile_sql("cleaned", "reject_reason IS NULL AND exclusion_rule IS NULL"),
        }
        cleaning = self._cleaning_summary(rows_validated, excluded_rows, preview_rows)
        transformations = self._transformations(records_read, rows_rejected, rows_validated, rows_loaded,
                                                excluded_rows, cleaning)
        columns = self._column_roles(profiles["raw"])
        self._progress("profiling", 1.0)
        return {
            "schema_version": WAREHOUSE_SCHEMA_VERSION,
            "pipeline_version": PIPELINE_VERSION,
            "dataset_id": self.dataset_id,
            "version": self.version,
            "built_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "source": {
                "sha256": self.source_sha256,
                "size_bytes": self.source_path.stat().st_size,
                "encoding": self.cfg.encoding,
                "encoding_label": SUPPORTED_ENCODINGS.get(self.cfg.encoding, self.cfg.encoding),
                "delimiter": self.cfg.delimiter,
                "delimiter_label": SUPPORTED_DELIMITERS.get(self.cfg.delimiter, self.cfg.delimiter),
                "decimal_separator": self.cfg.decimal_separator,
                "date_format_group": self.cfg.date_format_group,
                "column_count": self.ncols,
                **self.reader_stats,
            },
            "counts": {
                "records_read": records_read,
                "rows_rejected": rows_rejected,
                "rows_validated": rows_validated,
                "rows_excluded": rows_excluded,
                "rows_loaded": rows_loaded,
                "retention_rate_pct": round(100.0 * rows_loaded / records_read, 4) if records_read else 0.0,
                "reconciles": records_read == rows_rejected + rows_excluded + rows_loaded,
            },
            "rejections": rejections,
            "rejection_checks": rejection_checks,
            "warnings": warnings,
            "cleaning": cleaning,
            "transformations": transformations,
            "calendar_checks": calendar_checks,
            "revenue_check": revenue_check,
            "profiles": profiles,
            "columns": columns,
            "capabilities": evaluate_capabilities(self.m),
        }

    @staticmethod
    def _lit(flag: bool) -> str:
        return "TRUE" if flag else "FALSE"

    def _warning_conditions(self) -> List[Tuple[str, str]]:
        conds: List[Tuple[str, str]] = []
        tol = float(self.cfg.revenue_tolerance)
        if self.has("invoice_no"):
            conds.append(("cancellation", "is_cancellation"))
        conds.append(("non_positive_quantity", "quantity <= 0"))
        if self.has("unit_price"):
            conds.append(("non_positive_unit_price", "unit_price <= 0"))
        if self.has("customer_id"):
            conds.append(("missing_customer_id", "customer_id IS NULL"))
        if self.has("description"):
            conds.append(("missing_description", "description IS NULL"))
        if self.has("country"):
            conds.append(("missing_country", "country IS NULL"))
        conds.append(("duplicate_line", "dup_rank > 1"))
        conds.append(("service_code", "is_service_code"))
        conds.append(("non_integer_quantity", "quantity <> floor(quantity)"))
        conds.append(("quantity_rounded", "quantity_exact IS NOT NULL AND CAST(quantity AS DECIMAL(38,10)) <> quantity_exact"))
        if self.has("unit_price"):
            conds.append(("unit_price_rounded",
                          "price_exact IS NOT NULL AND CAST(unit_price AS DECIMAL(38,10)) <> price_exact"))
        if self.has("unit_price") and self.has("revenue"):
            conds.append(("revenue_mismatch",
                          f"supplied_revenue IS NOT NULL AND abs(supplied_revenue - revenue) > {tol!r}"))
            conds.append(("invalid_supplied_revenue", "revenue_txt IS NOT NULL AND supplied_revenue IS NULL"))
        return conds

    def _warnings(self) -> List[Dict[str, Any]]:
        conds = self._warning_conditions()
        select = ", ".join(f"count(*) FILTER (WHERE coalesce({sql}, FALSE))" for _, sql in conds)
        values = self._one(f"SELECT {select} FROM stg.final WHERE reject_reason IS NULL", {}) if conds else []
        counts = {code: int(v) for (code, _), v in zip(conds, values)}
        out = []
        defs = {code: (label, desc) for code, label, desc in WARNING_DEFS}
        for code, _ in conds:
            label, desc = defs[code]
            out.append({"code": code, "label": label, "description": desc, "count": counts.get(code, 0),
                        "scope": "accepted rows"})
        if any(self.has(r) for r in CALENDAR_ROLES):
            label, desc = defs["calendar_mismatch"]
            out.append({"code": "calendar_mismatch", "label": label, "description": desc, "count": 0,
                        "scope": "accepted rows"})
        return out

    def _calendar_checks(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        base = "FROM stg.final WHERE reject_reason IS NULL"
        for role in CALENDAR_ROLES:
            if not self.has(role):
                continue
            col = f"cal_{role}"
            num = f"TRY_CAST({col} AS DECIMAL(18,4))"
            convention = None
            if role == "year":
                match = f"{num} = year(invoice_ts)"
            elif role == "quarter":
                q = (f"coalesce({num}, TRY_CAST(regexp_extract(upper({col}), "
                     f"'^(?:[0-9]{{4}}[- ]?)?Q([1-4])$', 1) AS DECIMAL(18,4)))")
                match = f"{q} = quarter(invoice_ts)"
            elif role == "month":
                match = f"{num} = month(invoice_ts)"
            elif role == "day":
                match = f"{num} = day(invoice_ts)"
            elif role == "hour":
                match = f"{num} = hour(invoice_ts)"
            elif role == "month_name":
                match = (f"lower(trim({col}, '.')) IN (lower(monthname(invoice_ts)), "
                         f"lower(strftime(invoice_ts, '%b')))")
            elif role == "year_month":
                norm = f"regexp_replace(replace({col}, '/', '-'), '^([0-9]{{4}})([0-9]{{2}})$', '\\1-\\2')"
                match = f"{norm} = strftime(invoice_ts, '%Y-%m')"
            else:  # day_of_week
                conv = self._one(f"""
                    SELECT count(*) FILTER (WHERE {num} = isodow(invoice_ts) - 1),
                           count(*) FILTER (WHERE {num} = isodow(invoice_ts)),
                           count(*) FILTER (WHERE {num} = dayofweek(invoice_ts)),
                           count(*) FILTER (WHERE {num} = dayofweek(invoice_ts) + 1)
                    {base} AND {num} IS NOT NULL""", {})
                names = ["monday_0", "iso_monday_1", "sunday_0", "sunday_1"]
                exprs = [f"isodow(invoice_ts) - 1", "isodow(invoice_ts)", "dayofweek(invoice_ts)",
                         "dayofweek(invoice_ts) + 1"]
                best = max(range(4), key=lambda i: int(conv[i] or 0)) if conv else 0
                convention = names[best] if conv and any(conv) else None
                match = (f"CASE WHEN {num} IS NOT NULL THEN {num} = {exprs[best]} "
                         f"ELSE lower(trim({col}, '.')) IN (lower(dayname(invoice_ts)), "
                         f"lower(strftime(invoice_ts, '%a'))) END")
            row = self._one(f"""
                SELECT count(*) FILTER (WHERE {col} IS NOT NULL),
                       count(*) FILTER (WHERE {col} IS NOT NULL AND coalesce({match}, FALSE)),
                       count(*) FILTER (WHERE {col} IS NOT NULL AND {match} IS NULL)
                {base}""", {})
            compared, matched, unparseable = (int(x) for x in row)
            examples = self._all(f"""
                SELECT line_no, {col}, strftime(invoice_ts, '%Y-%m-%d %H:%M:%S')
                {base} AND {col} IS NOT NULL AND NOT coalesce({match}, FALSE)
                ORDER BY record_no LIMIT 5""", {})
            results.append({
                "role": role,
                "label": ROLES[role].label,
                "column": self.cfg.columns[self.m[role]],
                "rows_compared": compared,
                "matches": matched,
                "mismatches": compared - matched,
                "unparseable": unparseable,
                "convention": convention,
                "examples": [{"line": int(r[0]), "supplied": r[1], "parsed_timestamp": r[2]} for r in examples],
                "_match_sql": f"({col} IS NULL OR coalesce({match}, FALSE))",
            })
        return results

    def _revenue_check(self) -> Optional[Dict[str, Any]]:
        if not (self.has("revenue") and self.has("unit_price")):
            return None
        tol = float(self.cfg.revenue_tolerance)
        row = self._one(f"""
            SELECT count(*) FILTER (WHERE supplied_revenue IS NOT NULL),
                   count(*) FILTER (WHERE supplied_revenue IS NOT NULL AND abs(supplied_revenue - revenue) > {tol!r}),
                   count(*) FILTER (WHERE revenue_txt IS NOT NULL AND supplied_revenue IS NULL),
                   max(abs(supplied_revenue - revenue)),
                   sum(supplied_revenue) FILTER (WHERE supplied_revenue IS NOT NULL),
                   sum(revenue) FILTER (WHERE supplied_revenue IS NOT NULL)
            FROM stg.final WHERE reject_reason IS NULL""", {})
        examples = self._all(f"""
            SELECT line_no, revenue_txt, CAST(revenue AS VARCHAR) FROM stg.final
            WHERE reject_reason IS NULL AND supplied_revenue IS NOT NULL AND abs(supplied_revenue - revenue) > {tol!r}
            ORDER BY record_no LIMIT 5""", {})
        return {
            "supplied_column": self.cfg.columns[self.m["revenue"]],
            "tolerance": tol,
            "rows_compared": int(row[0]),
            "mismatches": int(row[1]),
            "unparseable": int(row[2]),
            "max_abs_difference": _iso(row[3]) if row[3] is not None else None,
            "sum_supplied": _iso(row[4]) if row[4] is not None else None,
            "sum_computed": _iso(row[5]) if row[5] is not None else None,
            "revenue_used": "quantity x unit_price",
            "examples": [{"line": int(r[0]), "supplied": r[1], "computed": r[2]} for r in examples],
        }

    def _raw_profile(self, records_read: int, malformed_rows: int) -> Dict[str, Any]:
        parts = []
        for i in range(self.ncols):
            parts.append(f"count(*) FILTER (WHERE list_contains($null_tokens, lower(trim(c{i}, $ws))))")
            parts.append(f"count(DISTINCT CASE WHEN NOT list_contains($null_tokens, lower(trim(c{i}, $ws))) THEN c{i} END)")
        row = self._one("SELECT " + ", ".join(parts) + " FROM stg.raw", self.params)
        col_nulls = {self.cfg.columns[i]: int(row[2 * i]) for i in range(self.ncols)}
        col_distinct = {self.cfg.columns[i]: int(row[2 * i + 1]) for i in range(self.ncols)}
        all_cols = ", ".join(f"c{i}" for i in range(self.ncols))
        exact_dups = int(self._one(
            f"SELECT coalesce(sum(n - 1), 0) FROM (SELECT count(*) AS n FROM stg.raw GROUP BY {all_cols})", {})[0])
        text_keys = ["invoice_no", "stock_code", "description", "quantity_txt", "date_txt", "price_txt",
                     "customer_txt", "country"]
        dup_lines = int(self._one(
            "SELECT coalesce(sum(n - 1), 0) FROM (SELECT count(*) AS n FROM stg.final GROUP BY "
            + ", ".join(text_keys) + ")", {})[0])
        roles = self._one(f"""
            SELECT count(*) FILTER (WHERE date_txt IS NOT NULL AND invoice_ts IS NULL),
                   count(*) FILTER (WHERE quantity_txt IS NOT NULL AND quantity IS NULL),
                   count(*) FILTER (WHERE price_txt IS NOT NULL AND unit_price IS NULL),
                   count(*) FILTER (WHERE is_cancellation),
                   count(*) FILTER (WHERE quantity <= 0),
                   count(*) FILTER (WHERE unit_price <= 0),
                   count(*) FILTER (WHERE customer_txt IS NULL AND {self._lit(self.has('customer_id'))}),
                   min(invoice_ts), max(invoice_ts)
            FROM stg.final""", {})

        def distinct_of(role: str) -> Optional[int]:
            idx = self.m.get(role)
            return col_distinct[self.cfg.columns[idx]] if idx is not None else None

        def nulls_of(role: str) -> Optional[int]:
            idx = self.m.get(role)
            return col_nulls[self.cfg.columns[idx]] if idx is not None else None

        return {
            "stage": "raw",
            "rows": records_read,
            "rows_profiled": records_read - malformed_rows,
            "column_count": self.ncols,
            "null_counts_by_column": col_nulls,
            "distinct_counts_by_column": col_distinct,
            "null_counts": {role: nulls_of(role) for role in ROLES if self.has(role) and role not in CALENDAR_ROLES},
            "total_null_values": sum(col_nulls.values()),
            "exact_duplicate_records": exact_dups,
            "duplicate_lines": dup_lines,
            "invalid_dates": int(roles[0]),
            "invalid_quantity": int(roles[1]),
            "invalid_unit_price": int(roles[2]) if self.has("unit_price") else None,
            "cancellations": int(roles[3]) if self.has("invoice_no") else None,
            "non_positive_quantity": int(roles[4]),
            "non_positive_unit_price": int(roles[5]) if self.has("unit_price") else None,
            "missing_customer_id": int(roles[6]) if self.has("customer_id") else None,
            "unique_invoices": distinct_of("invoice_no"),
            "unique_products": distinct_of("stock_code"),
            "unique_customers": distinct_of("customer_id"),
            "unique_countries": distinct_of("country"),
            "date_min": _iso(roles[7]),
            "date_max": _iso(roles[8]),
            "total_quantity": None,
            "total_revenue": None,
        }

    def _stage_profile_sql(self, stage: str, cond: str) -> Dict[str, Any]:
        roles = [r for r in ROLES if r not in CALENDAR_ROLES and self.has(r)]
        typed = {
            "invoice_no": "invoice_no", "stock_code": "stock_code", "description": "description",
            "quantity": "quantity", "invoice_date": "invoice_ts", "unit_price": "unit_price",
            "customer_id": "customer_id", "country": "country", "category": "category",
            "revenue": "supplied_revenue",
        }
        null_parts = ", ".join(f"count(*) FILTER (WHERE {typed[r]} IS NULL)" for r in roles)
        row = self._one(f"""
            SELECT count(*),
                   count(DISTINCT invoice_no), count(DISTINCT stock_code), count(DISTINCT customer_id),
                   count(DISTINCT country), min(invoice_ts), max(invoice_ts), sum(quantity), sum(revenue),
                   count(*) FILTER (WHERE is_cancellation), count(*) FILTER (WHERE quantity <= 0),
                   count(*) FILTER (WHERE unit_price <= 0), count(*) FILTER (WHERE customer_id IS NULL)
                   {(', ' + null_parts) if null_parts else ''}
            FROM stg.final WHERE {cond}""", {})
        keys = ["invoice_no", "stock_code", "description", "quantity", "invoice_ts", "unit_price",
                "customer_id", "country"]
        dups = int(self._one(
            f"SELECT coalesce(sum(n - 1), 0) FROM (SELECT count(*) AS n FROM stg.final WHERE {cond} "
            f"GROUP BY {', '.join(keys)})", {})[0])
        nulls = {r: int(row[13 + i]) for i, r in enumerate(roles)}
        return {
            "stage": stage,
            "rows": int(row[0]),
            "column_count": len(roles),
            "null_counts": nulls,
            "total_null_values": sum(nulls.values()),
            "exact_duplicate_records": None,
            "duplicate_lines": dups,
            "invalid_dates": 0,
            "invalid_quantity": 0,
            "invalid_unit_price": 0 if self.has("unit_price") else None,
            "cancellations": int(row[9]) if self.has("invoice_no") else None,
            "non_positive_quantity": int(row[10]),
            "non_positive_unit_price": int(row[11]) if self.has("unit_price") else None,
            "missing_customer_id": int(row[12]) if self.has("customer_id") else None,
            "unique_invoices": int(row[1]),
            "unique_products": int(row[2]),
            "unique_customers": int(row[3]) if self.has("customer_id") else None,
            "unique_countries": int(row[4]) if self.has("country") else None,
            "date_min": _iso(row[5]),
            "date_max": _iso(row[6]),
            "total_quantity": _iso(row[7]) if row[7] is not None else "0",
            "total_revenue": _iso(row[8]) if row[8] is not None else "0",
        }

    def _cleaning_summary(self, rows_validated: int, excluded: Dict[str, int], preview: Dict[str, int]) -> Dict[str, Any]:
        def applicable(code: str) -> Tuple[bool, str]:
            if code == "remove_missing_customer_id" and not self.has("customer_id"):
                return False, "No customer ID column is mapped."
            if code == "remove_missing_description" and not self.has("description"):
                return False, "No description column is mapped."
            if code == "remove_non_positive_unit_price" and not self.has("unit_price"):
                return False, "No unit price column is mapped."
            return True, ""

        def build(rows: Dict[str, int], enabled_project: bool) -> List[Dict[str, Any]]:
            remaining = rows_validated
            out = []
            rules = list(CLEANING_RULES) + [SERVICE_RULE]
            for code, label, desc in rules:
                enabled = enabled_project if code != SERVICE_RULE[0] else self.cfg.exclude_service_codes
                ok, note = applicable(code)
                removed = rows.get(code, 0)
                out.append({
                    "code": code, "label": label, "description": desc,
                    "enabled": enabled, "applicable": ok, "note": note,
                    "rows_before": remaining, "rows_removed": removed, "rows_after": remaining - removed,
                })
                remaining -= removed
            return out

        return {
            "applied": self.cfg.apply_cleaning,
            "exclude_service_codes": self.cfg.exclude_service_codes,
            "order_note": "Rules run in the listed order; a row is counted under the first rule that removes it.",
            "rules": build(excluded, self.cfg.apply_cleaning),
            "preview_if_applied": None if self.cfg.apply_cleaning else build(preview, True),
        }

    def _transformations(self, records_read: int, rows_rejected: int, rows_validated: int, rows_loaded: int,
                         excluded: Dict[str, int], cleaning: Dict[str, Any]) -> List[Dict[str, Any]]:
        steps: List[Dict[str, Any]] = []

        def add(code: str, label: str, rows_in: int, rows_out: int, detail: str, **extra: Any) -> None:
            steps.append({"step": len(steps) + 1, "code": code, "label": label, "rows_in": rows_in,
                          "rows_removed": rows_in - rows_out, "rows_out": rows_out, "detail": detail, **extra})

        rs = self.reader_stats
        add("parse_csv", "Parse CSV", records_read, records_read,
            f"{records_read:,} data records read ({SUPPORTED_ENCODINGS.get(self.cfg.encoding, self.cfg.encoding)}, "
            f"{SUPPORTED_DELIMITERS.get(self.cfg.delimiter, 'custom').lower()} delimiter). "
            f"Blank lines skipped: {rs.get('blank_lines_skipped', 0):,}. Trailing empty fields removed on "
            f"{rs.get('trailing_empty_fields_trimmed', 0):,} records. NUL bytes found: {rs.get('nul_bytes_replaced', 0):,}.")

        mapped = [(r, self.cfg.columns[i]) for r, i in self.m.items() if i is not None]
        unmapped = [c for i, c in enumerate(self.cfg.columns) if i not in self.m.values()]
        add("map_columns", "Map source columns to canonical roles", records_read, records_read,
            "; ".join(f"{col} -> {role}" for role, col in mapped)
            + (f". Not loaded (kept in the raw upload only): {', '.join(unmapped)}" if unmapped else ""),
            values_changed=0)

        trims = []
        nulls = []
        for role, idx in self.m.items():
            if idx is None or role in CALENDAR_ROLES:
                continue
            row = self._one(f"""
                SELECT count(*) FILTER (WHERE c{idx} <> trim(c{idx}, $ws) AND trim(c{idx}, $ws) <> ''),
                       count(*) FILTER (WHERE trim(c{idx}, $ws) <> '' AND list_contains($null_tokens, lower(trim(c{idx}, $ws))))
                FROM stg.raw""", self.params)
            if int(row[0]):
                trims.append(f"{role}: {int(row[0]):,}")
            if int(row[1]):
                nulls.append(f"{role}: {int(row[1]):,}")
        total_trim = sum(int(t.split(": ")[1].replace(",", "")) for t in trims)
        add("trim_whitespace", "Trim surrounding whitespace", records_read, records_read,
            ("Values changed — " + "; ".join(trims)) if trims else "No value had surrounding whitespace.",
            values_changed=total_trim)
        total_null = sum(int(t.split(": ")[1].replace(",", "")) for t in nulls)
        add("null_tokens", "Treat null tokens as missing", records_read, records_read,
            (f"Tokens {', '.join(repr(t) for t in self.cfg.null_tokens if t)} converted to NULL — " + "; ".join(nulls))
            if nulls else "No null tokens (nan, NULL, N/A, ...) found in mapped columns.",
            values_changed=total_null)

        if self.has("customer_id"):
            fixed = int(self._one(
                "SELECT count(*) FROM stg.final WHERE customer_txt IS NOT NULL AND customer_txt <> customer_id", {})[0])
            add("customer_id_float_suffix", "Normalise float-style customer IDs", records_read, records_read,
                f"{fixed:,} customer IDs such as '12345.0' were stored as '12345' (leading zeros and letters untouched).",
                values_changed=fixed)

        reasons = ", ".join(f"{r['code']}={r['count']:,}" for r in self._rejection_rows()) or "none"
        add("validate_types", "Validate keys, timestamps and numbers", records_read, rows_validated,
            f"{rows_rejected:,} records rejected (primary reasons: {reasons}). Timestamps parsed with the "
            f"'{self.cfg.date_format_group}' format group; quantity DECIMAL(18,4), unit price DECIMAL(18,6).")

        if self.has("unit_price"):
            add("derive_revenue", "Derive line revenue", rows_validated, rows_validated,
                "total_revenue = quantity x unit_price, exact decimal arithmetic rounded to 6 decimal places"
                + (" (the supplied revenue column is kept for reconciliation only)." if self.has("revenue") else "."),
                values_changed=rows_validated)
        else:
            add("derive_revenue", "Use supplied line revenue", rows_validated, rows_validated,
                "No unit price is mapped; the supplied revenue column is the line revenue and unit_price is NULL.",
                values_changed=0)
        add("derive_calendar", "Derive date hierarchy", rows_validated, rows_validated,
            "date_key (YYYYMMDD), year, quarter, month, month name, day, weekday, ISO week and year-month "
            "derived from the parsed timestamp" + (
                "; supplied calendar columns were only compared, never used." if any(self.has(r) for r in CALENDAR_ROLES) else "."),
            values_changed=rows_validated)

        remaining = rows_validated
        for rule in cleaning["rules"]:
            if not rule["enabled"]:
                continue
            removed = excluded.get(rule["code"], 0)
            add(f"cleaning:{rule['code']}", rule["label"], remaining, remaining - removed,
                rule["note"] or rule["description"])
            remaining -= removed
        add("load_warehouse", "Load star schema", rows_loaded, rows_loaded,
            "One fact row per remaining record; dimension keys assigned deterministically.")
        return steps

    def _rejection_rows(self) -> List[Dict[str, Any]]:
        rows = self._all(
            "SELECT reason, count(*) FROM (SELECT reject_reason AS reason FROM stg.final WHERE reject_reason IS NOT NULL"
            " UNION ALL SELECT reason FROM stg.malformed) GROUP BY reason ORDER BY 2 DESC", {})
        return [{"code": r[0], "count": int(r[1])} for r in rows]

    def _column_roles(self, raw_profile: Dict[str, Any]) -> List[Dict[str, Any]]:
        role_of = {idx: role for role, idx in self.m.items() if idx is not None}
        out = []
        for i, name in enumerate(self.cfg.columns):
            role = role_of.get(i)
            out.append({
                "index": i,
                "name": name,
                "normalized": normalize_header(name),
                "role": role,
                "role_label": ROLES[role].label if role else None,
                "usage": ("checked against timestamp" if role in CALENDAR_ROLES else "loaded") if role else "not loaded",
                "raw_nulls": raw_profile["null_counts_by_column"].get(name),
                "raw_distinct": raw_profile["distinct_counts_by_column"].get(name),
            })
        return out

    # ── stage 5: star schema ────────────────────────────────────────────────

    def _stage_warehouse(self) -> None:
        self._progress("building_warehouse", 0.0)
        ddl = (settings.MIGRATIONS_DIR / "duckdb" / "001_retail_star_schema.sql").read_text(encoding="utf-8")
        self._exec(ddl)
        self._progress("building_warehouse", 0.1)

        self._exec("""
            INSERT INTO dim_date
            WITH bounds AS (SELECT CAST(min(invoice_ts) AS DATE) AS lo, CAST(max(invoice_ts) AS DATE) AS hi FROM stg.loaded),
                 sold AS (SELECT DISTINCT CAST(invoice_ts AS DATE) AS d FROM stg.loaded),
                 cal AS (SELECT CAST(g.d AS DATE) AS d FROM bounds, generate_series(bounds.lo, bounds.hi, INTERVAL 1 DAY) AS g(d))
            SELECT CAST(strftime(cal.d, '%Y%m%d') AS INTEGER), cal.d, year(cal.d), quarter(cal.d), month(cal.d),
                   monthname(cal.d), day(cal.d), dayname(cal.d), isodow(cal.d), weekofyear(cal.d),
                   isodow(cal.d) IN (6, 7), strftime(cal.d, '%Y-%m'),
                   CAST(year(cal.d) AS VARCHAR) || '-Q' || CAST(quarter(cal.d) AS VARCHAR),
                   sold.d IS NOT NULL
            FROM cal LEFT JOIN sold ON sold.d = cal.d
        """)
        self._progress("building_warehouse", 0.25)

        params = {"service_codes": [c.upper() for c in self.cfg.service_codes]}
        self._exec(f"""
            INSERT INTO dim_product
            WITH desc_stats AS (
                SELECT stock_code, description, count(*) AS n, max(invoice_ts) AS last_seen
                FROM stg.loaded WHERE description IS NOT NULL GROUP BY stock_code, description
            ), desc_ranked AS (
                SELECT stock_code, description,
                       ROW_NUMBER() OVER (PARTITION BY stock_code ORDER BY n DESC, last_seen DESC, description ASC) AS rk,
                       count(*) OVER (PARTITION BY stock_code) AS variants
                FROM desc_stats
            ), cat_stats AS (
                SELECT stock_code, category, count(*) AS n, max(invoice_ts) AS last_seen
                FROM stg.loaded WHERE category IS NOT NULL GROUP BY stock_code, category
            ), cat_ranked AS (
                SELECT stock_code, category,
                       ROW_NUMBER() OVER (PARTITION BY stock_code ORDER BY n DESC, last_seen DESC, category ASC) AS rk
                FROM cat_stats
            ), codes AS (SELECT DISTINCT stock_code FROM stg.loaded)
            SELECT ROW_NUMBER() OVER (ORDER BY codes.stock_code) AS product_key,
                   codes.stock_code, d.description, coalesce(d.variants, 0), c.category,
                   coalesce({self._service_expr('codes.stock_code')}, FALSE)
            FROM codes
            LEFT JOIN desc_ranked d ON d.stock_code = codes.stock_code AND d.rk = 1
            LEFT JOIN cat_ranked c ON c.stock_code = codes.stock_code AND c.rk = 1
        """, params)
        self._progress("building_warehouse", 0.4)

        self._exec("""
            INSERT INTO dim_customer
            SELECT 0, NULL, 'Unknown customer', TRUE WHERE EXISTS (SELECT 1 FROM stg.loaded WHERE customer_id IS NULL)
            UNION ALL
            SELECT ROW_NUMBER() OVER (ORDER BY customer_id), customer_id, customer_id, FALSE
            FROM (SELECT DISTINCT customer_id FROM stg.loaded WHERE customer_id IS NOT NULL)
        """)
        self._exec("""
            INSERT INTO dim_geography
            SELECT 0, NULL, 'Unknown', TRUE WHERE EXISTS (SELECT 1 FROM stg.loaded WHERE country IS NULL)
            UNION ALL
            SELECT ROW_NUMBER() OVER (ORDER BY country), country, country, FALSE
            FROM (SELECT DISTINCT country FROM stg.loaded WHERE country IS NOT NULL)
        """)
        self._progress("building_warehouse", 0.5)

        self._exec("""
            INSERT INTO fact_sales
            SELECT ROW_NUMBER() OVER (ORDER BY l.record_no) AS sales_key,
                   l.record_no, l.line_no, l.invoice_no,
                   CAST(strftime(l.invoice_ts, '%Y%m%d') AS INTEGER),
                   p.product_key,
                   CASE WHEN l.customer_id IS NULL THEN 0 ELSE c.customer_key END,
                   CASE WHEN l.country IS NULL THEN 0 ELSE g.geography_key END,
                   l.invoice_ts, l.quantity, l.unit_price, l.revenue, l.supplied_revenue,
                   l.description, l.is_cancellation
            FROM stg.loaded l
            JOIN dim_product p ON p.stock_code = l.stock_code
            LEFT JOIN dim_customer c ON c.customer_id = l.customer_id
            LEFT JOIN dim_geography g ON g.country = l.country
        """)
        self._progress("building_warehouse", 0.8)

        self._exec("""
            INSERT INTO audit_row_outcome
            SELECT record_no, line_no,
                   CASE WHEN reject_reason IS NOT NULL THEN 'rejected'
                        WHEN exclusion_rule IS NOT NULL THEN 'excluded' ELSE 'loaded' END,
                   coalesce(reject_reason, exclusion_rule)
            FROM stg.final
            UNION ALL
            SELECT record_no, line_no, 'rejected', reason FROM stg.malformed
        """)
        raw_json = "to_json([" + ", ".join(f"left(r.c{i}, 500)" for i in range(self.ncols)) + "])::VARCHAR"
        self._exec(f"""
            INSERT INTO audit_issue_sample
            SELECT kind, code, record_no, line_no, raw_values FROM (
                SELECT 'rejected' AS kind, f.reject_reason AS code, f.record_no, f.line_no, {raw_json} AS raw_values,
                       ROW_NUMBER() OVER (PARTITION BY f.reject_reason ORDER BY f.record_no) AS rn
                FROM stg.final f JOIN stg.raw r ON r.record_no = f.record_no
                WHERE f.reject_reason IS NOT NULL
                UNION ALL
                SELECT 'excluded', f.exclusion_rule, f.record_no, f.line_no, {raw_json},
                       ROW_NUMBER() OVER (PARTITION BY f.exclusion_rule ORDER BY f.record_no)
                FROM stg.final f JOIN stg.raw r ON r.record_no = f.record_no
                WHERE f.exclusion_rule IS NOT NULL
                UNION ALL
                SELECT 'rejected', reason, record_no, line_no, raw_values,
                       ROW_NUMBER() OVER (PARTITION BY reason ORDER BY record_no)
                FROM stg.malformed
            ) WHERE rn <= {SAMPLES_PER_CODE}
        """)
        for code, cond in self._warning_conditions():
            self._exec(f"""
                INSERT INTO audit_issue_sample
                SELECT 'warning', '{code}', f.record_no, f.line_no, {raw_json}
                FROM stg.final f JOIN stg.raw r ON r.record_no = f.record_no
                WHERE f.reject_reason IS NULL AND coalesce({cond}, FALSE)
                ORDER BY f.record_no LIMIT {SAMPLES_PER_CODE}
            """)
        self._progress("building_warehouse", 1.0)

    # ── stage 6: verification ───────────────────────────────────────────────

    def _stage_verify(self, analysis: Dict[str, Any]):
        self._progress("verifying", 0.0)
        counts = analysis["counts"]
        checks: List[Dict[str, Any]] = []

        def check(name: str, passed: bool, detail: str) -> None:
            checks.append({"check": name, "passed": bool(passed), "detail": detail})

        outcome = self._one("""
            SELECT count(*), count(DISTINCT record_no),
                   count(*) FILTER (WHERE outcome = 'loaded'),
                   count(*) FILTER (WHERE outcome = 'rejected'),
                   count(*) FILTER (WHERE outcome = 'excluded')
            FROM audit_row_outcome""", {})
        check("every_record_accounted_once",
              int(outcome[0]) == counts["records_read"] == int(outcome[1]),
              f"{int(outcome[0]):,} outcome rows for {counts['records_read']:,} records read.")
        check("outcomes_reconcile",
              (int(outcome[2]), int(outcome[3]), int(outcome[4])) ==
              (counts["rows_loaded"], counts["rows_rejected"], counts["rows_excluded"]),
              f"loaded {int(outcome[2]):,} + rejected {int(outcome[3]):,} + excluded {int(outcome[4]):,}.")

        fact_rows, fact_distinct_src = (int(x) for x in self._one(
            "SELECT count(*), count(DISTINCT source_record_no) FROM fact_sales", {}))
        check("fact_rows_equal_loaded", fact_rows == counts["rows_loaded"],
              f"fact_sales has {fact_rows:,} rows; {counts['rows_loaded']:,} records were accepted for loading.")
        check("fact_grain_one_row_per_source_record", fact_rows == fact_distinct_src,
              "source_record_no is unique in fact_sales (transaction-line grain).")
        missing_lineage = int(self._one("""
            SELECT count(*) FROM audit_row_outcome o
            LEFT JOIN fact_sales f ON f.source_record_no = o.record_no
            WHERE o.outcome = 'loaded' AND f.sales_key IS NULL""", {})[0])
        check("loaded_records_present_in_facts", missing_lineage == 0,
              f"{missing_lineage} loaded records missing from fact_sales.")

        orphans = self._one("""
            SELECT (SELECT count(*) FROM fact_sales f LEFT JOIN dim_date d USING (date_key) WHERE d.date_key IS NULL),
                   (SELECT count(*) FROM fact_sales f LEFT JOIN dim_product p USING (product_key) WHERE p.product_key IS NULL),
                   (SELECT count(*) FROM fact_sales f LEFT JOIN dim_customer c USING (customer_key) WHERE c.customer_key IS NULL),
                   (SELECT count(*) FROM fact_sales f LEFT JOIN dim_geography g USING (geography_key) WHERE g.geography_key IS NULL)
        """, {})
        check("referential_integrity", all(int(x) == 0 for x in orphans),
              "Orphan facts (date, product, customer, geography): " + ", ".join(str(int(x)) for x in orphans) + ".")

        dims = self._one("""
            SELECT (SELECT count(*) - count(DISTINCT stock_code) FROM dim_product),
                   (SELECT count(*) - count(DISTINCT customer_id) - count(*) FILTER (WHERE customer_id IS NULL) FROM dim_customer),
                   (SELECT count(*) - count(DISTINCT country) - count(*) FILTER (WHERE country IS NULL) FROM dim_geography),
                   (SELECT count(*) - count(DISTINCT full_date) FROM dim_date)
        """, {})
        check("dimension_natural_keys_unique", all(int(x) == 0 for x in dims),
              "Duplicate natural keys (product, customer, geography, date): " + ", ".join(str(int(x)) for x in dims) + ".")

        staged_rev, fact_rev = self._one(
            "SELECT (SELECT sum(revenue) FROM stg.loaded), (SELECT sum(total_revenue) FROM fact_sales)", {})
        check("revenue_reconciles_exactly", staged_rev == fact_rev,
              f"Sum of loaded line revenue {_iso(staged_rev)} vs fact_sales {_iso(fact_rev)} (exact decimal).")

        bad_rev = int(self._one("""
            SELECT count(*) FROM fact_sales
            WHERE unit_price IS NOT NULL AND total_revenue <>
                  TRY_CAST(CAST(quantity AS DECIMAL(38,4)) * CAST(unit_price AS DECIMAL(38,6)) AS DECIMAL(18,6))""", {})[0])
        check("row_revenue_consistent", bad_rev == 0, f"{bad_rev} fact rows where total_revenue != quantity x unit_price.")

        bad_dates = int(self._one("""
            SELECT count(*) FROM fact_sales f JOIN dim_date d USING (date_key)
            WHERE f.date_key <> CAST(strftime(f.invoice_date, '%Y%m%d') AS INTEGER)
               OR d.full_date <> CAST(f.invoice_date AS DATE)""", {})[0])
        check("date_keys_consistent", bad_dates == 0, f"{bad_dates} fact rows whose date_key disagrees with invoice_date.")

        cancel_mismatch = int(self._one(
            "SELECT count(*) FROM fact_sales WHERE is_cancellation <> coalesce(upper(invoice_no) LIKE 'C%', FALSE)", {})[0])
        check("cancellation_flags_consistent", cancel_mismatch == 0, f"{cancel_mismatch} inconsistent cancellation flags.")

        wh = self._warehouse_profile()
        cleaned = analysis["profiles"]["cleaned"]
        compare_keys = ["rows", "unique_invoices", "unique_products", "unique_customers", "unique_countries",
                        "date_min", "date_max", "total_quantity", "total_revenue", "cancellations",
                        "non_positive_quantity", "missing_customer_id", "duplicate_lines"]
        diffs = [k for k in compare_keys if _norm_val(cleaned.get(k)) != _norm_val(wh.get(k))]
        check("warehouse_matches_cleaned_profile", not diffs,
              "Warehouse profile equals the cleaned-stage profile." if not diffs
              else "Differences in: " + ", ".join(diffs))

        tables = {}
        for t in ("fact_sales", "dim_date", "dim_product", "dim_customer", "dim_geography",
                  "audit_row_outcome", "audit_issue_sample"):
            tables[t] = int(self._one(f"SELECT count(*) FROM {t}", {})[0])
        unknown = self._one("""
            SELECT (SELECT count(*) FROM dim_customer WHERE is_unknown), (SELECT count(*) FROM dim_geography WHERE is_unknown),
                   (SELECT count(*) FROM fact_sales WHERE customer_key = 0), (SELECT count(*) FROM fact_sales WHERE geography_key = 0),
                   (SELECT count(*) FROM dim_date WHERE has_sales)""", {})
        warehouse_info = {
            "tables": tables,
            "grain": "One fact_sales row per accepted source record (source_record_no).",
            "unknown_customer_member_used": bool(unknown[0]),
            "unknown_geography_member_used": bool(unknown[1]),
            "facts_with_unknown_customer": int(unknown[2]),
            "facts_with_unknown_geography": int(unknown[3]),
            "calendar_days": tables["dim_date"],
            "calendar_days_with_sales": int(unknown[4]),
            "description_rule": "Most frequent non-empty description per stock code; ties -> most recently used; "
                                "then lexicographically smallest.",
        }
        self._progress("verifying", 1.0)
        failed = [c for c in checks if not c["passed"]]
        if failed:
            raise VerificationFailed(
                "Warehouse verification failed: " + "; ".join(f"{c['check']} ({c['detail']})" for c in failed),
                details={"checks": checks},
            )
        return checks, wh, warehouse_info

    def _warehouse_profile(self) -> Dict[str, Any]:
        row = self._one("""
            SELECT count(*), count(DISTINCT f.invoice_no), count(DISTINCT f.product_key),
                   count(DISTINCT f.customer_key) FILTER (WHERE f.customer_key <> 0),
                   count(DISTINCT f.geography_key) FILTER (WHERE f.geography_key <> 0),
                   min(f.invoice_date), max(f.invoice_date), sum(f.quantity), sum(f.total_revenue),
                   count(*) FILTER (WHERE f.is_cancellation), count(*) FILTER (WHERE f.quantity <= 0),
                   count(*) FILTER (WHERE f.unit_price <= 0), count(*) FILTER (WHERE f.customer_key = 0),
                   count(*) FILTER (WHERE f.line_description IS NULL), count(*) FILTER (WHERE f.geography_key = 0),
                   count(*) FILTER (WHERE f.unit_price IS NULL), count(*) FILTER (WHERE f.supplied_revenue IS NULL)
            FROM fact_sales f""", {})
        dups = int(self._one("""
            SELECT coalesce(sum(n - 1), 0) FROM (
                SELECT count(*) AS n FROM fact_sales
                GROUP BY invoice_no, product_key, line_description, quantity, invoice_date, unit_price,
                         customer_key, geography_key)""", {})[0])
        nulls: Dict[str, int] = {}
        if self.has("description"):
            nulls["description"] = int(row[13])
        if self.has("customer_id"):
            nulls["customer_id"] = int(row[12])
        if self.has("country"):
            nulls["country"] = int(row[14])
        if self.has("unit_price"):
            nulls["unit_price"] = int(row[15])
        if self.has("revenue"):
            nulls["revenue"] = int(row[16])
        for role in ("invoice_no", "stock_code", "quantity", "invoice_date"):
            nulls[role] = 0
        if self.has("category"):
            nulls["category"] = int(self._one(
                "SELECT count(*) FROM fact_sales f JOIN dim_product p USING (product_key) WHERE p.category IS NULL", {})[0])
        return {
            "stage": "warehouse",
            "rows": int(row[0]),
            "column_count": int(self._one(
                "SELECT count(*) FROM duckdb_columns() WHERE table_name = 'fact_sales' AND database_name = current_database()",
                {})[0]),
            "null_counts": nulls,
            "total_null_values": sum(nulls.values()),
            "exact_duplicate_records": None,
            "duplicate_lines": dups,
            "invalid_dates": 0,
            "invalid_quantity": 0,
            "invalid_unit_price": 0 if self.has("unit_price") else None,
            "cancellations": int(row[9]) if self.has("invoice_no") else None,
            "non_positive_quantity": int(row[10]),
            "non_positive_unit_price": int(row[11]) if self.has("unit_price") else None,
            "missing_customer_id": int(row[12]) if self.has("customer_id") else None,
            "unique_invoices": int(row[1]),
            "unique_products": int(row[2]),
            "unique_customers": int(row[3]) if self.has("customer_id") else None,
            "unique_countries": int(row[4]) if self.has("country") else None,
            "date_min": _iso(row[5]),
            "date_max": _iso(row[6]),
            "total_quantity": _iso(row[7]) if row[7] is not None else "0",
            "total_revenue": _iso(row[8]) if row[8] is not None else "0",
        }

    # ── stage 7: finalize ───────────────────────────────────────────────────

    def _finalize(self, analysis: Dict[str, Any]) -> None:
        self._progress("publishing", 0.0)
        meta = {
            "dataset_id": self.dataset_id,
            "version": str(self.version),
            "schema_version": str(WAREHOUSE_SCHEMA_VERSION),
            "pipeline_version": PIPELINE_VERSION,
            "source_sha256": self.source_sha256,
            "built_at": analysis["built_at"],
            "config_json": json.dumps(self.cfg.to_dict(), sort_keys=True),
        }
        frame = pd.DataFrame({"key": list(meta), "value": list(meta.values())})
        self.con.register("meta_frame", frame)
        try:
            self._exec("INSERT INTO meta_dataset SELECT key, value FROM meta_frame")
        finally:
            self.con.unregister("meta_frame")
        role_of = {idx: role for role, idx in self.m.items() if idx is not None}
        cols = pd.DataFrame({
            "column_index": list(range(self.ncols)),
            "source_name": self.cfg.columns,
            "normalized_name": [normalize_header(c) for c in self.cfg.columns],
            "role": [role_of.get(i) for i in range(self.ncols)],
        })
        self.con.register("cols_frame", cols)
        try:
            self._exec("INSERT INTO meta_source_columns SELECT * FROM cols_frame")
        finally:
            self.con.unregister("cols_frame")
        self._exec("DETACH stg")
        self._exec("CHECKPOINT")


class _NothingToLoad(Exception):
    """Internal: every record was rejected or excluded; carries the audit analysis."""

    def __init__(self, analysis: Dict[str, Any]) -> None:
        super().__init__("No rows remain to load.")
        self.analysis = analysis


NothingToLoad = _NothingToLoad


def _compact_json(fields: List[str], limit: int = 4000) -> str:
    """JSON array of raw fields that always stays valid JSON and under `limit` characters."""
    values = [f[:500] for f in fields[:200]]
    text = json.dumps(values, ensure_ascii=False)
    while len(text) > limit and values:
        values = [v[: max(len(v) // 2, 20)] for v in values] if max(len(v) for v in values) > 20 else values[:-1]
        text = json.dumps(values, ensure_ascii=False)
    return text


def _norm_val(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return Decimal(value).normalize()
        except Exception:
            return value
    if isinstance(value, (int, float)):
        return Decimal(str(value)).normalize()
    return value
