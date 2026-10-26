"""
DuckDB Embedded High-Performance OLAP Engine and Star Schema Warehouse.
Replaces slow Pandas groupbys and unconfigured PostgreSQL with local DuckDB.
Supports ANSI SQL GROUP BY ROLLUP, CUBE, GROUPING SETS, and GROUPING() flags.
Zero external configuration, isolated storage per dataset, sub-second queries on 770k+ rows.
"""

from __future__ import annotations

import os
import re
import time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import duckdb
from pydantic import BaseModel, Field

from src.config import settings

# Directory for storing per-dataset DuckDB databases
DATA_WAREHOUSE_DIR = settings.DATA_WAREHOUSE_DIR
DATA_WAREHOUSE_DIR.mkdir(parents=True, exist_ok=True)


# ─── Pydantic State & Request Models ──────────────────────────────────────────

class OlapLevels(BaseModel):
    time: str = "year"        # "all" | "year" | "quarter" | "month" | "day"
    geo: str = "country"      # "all" | "country"
    product: str = "product"  # "all" | "product"


class OlapFilters(BaseModel):
    time: List[str] = Field(default_factory=list)
    geo: List[str] = Field(default_factory=list)
    product: List[str] = Field(default_factory=list)
    customers: List[str] = Field(default_factory=list)
    exclude_service_codes: bool = False


class OlapFocus(BaseModel):
    kind: str = "none"        # "none" | "slice" | "dice" | "drilldown" | "member" | "total"
    axis: Optional[str] = None
    value: Optional[str] = None
    members: List[str] = Field(default_factory=list)
    axes: Dict[str, Any] = Field(default_factory=dict)


class OlapState(BaseModel):
    dataset_id: str = "online_retail_ii"
    levels: OlapLevels = Field(default_factory=OlapLevels)
    filters: OlapFilters = Field(default_factory=OlapFilters)
    focus: OlapFocus = Field(default_factory=OlapFocus)
    axisOrder: List[str] = Field(default_factory=lambda: ["time", "geo", "product"])
    measure: str = "revenue"   # "revenue" | "quantity" | "invoices"
    showTotals: bool = False   # CUBE mode with grouping sets
    topN: int = 6              # Visible members per axis
    scale: str = "linear"      # "linear" | "sqrt" | "log"


# ─── DuckDB Warehouse Manager ────────────────────────────────────────────────

class DuckDBWarehouse:
    """Manages DuckDB star-schema database files and query execution."""

    _connections: Dict[str, duckdb.DuckDBPyConnection] = {}

    @classmethod
    def get_db_path(cls, dataset_id: str) -> Path:
        """Returns the file path for a dataset's isolated DuckDB database."""
        safe_id = re.sub(r"[^a-zA-Z0-9_]+", "_", dataset_id).strip("_")
        return DATA_WAREHOUSE_DIR / f"warehouse_{safe_id}.duckdb"

    @classmethod
    def get_connection(cls, dataset_id: str, read_only: bool = True) -> duckdb.DuckDBPyConnection:
        """Returns or opens a DuckDB connection for the specified dataset."""
        db_path = cls.get_db_path(dataset_id)
        
        # If DB doesn't exist, check if we can initialize online_retail_ii from cleaned CSV
        if not db_path.exists() and dataset_id in ("online_retail_ii", "default", "active"):
            cleaned_csv = settings.CLEANED_DATA_FILE
            if cleaned_csv.exists():
                cls.build_warehouse_from_csv(cleaned_csv, dataset_id="online_retail_ii")

        if not db_path.exists():
            raise FileNotFoundError(f"Warehouse database for dataset '{dataset_id}' does not exist.")

        # In DuckDB, open connection
        con = duckdb.connect(str(db_path), read_only=read_only)
        return con

    @classmethod
    def close_all(cls):
        """Closes all cached connections."""
        for con in cls._connections.values():
            try:
                con.close()
            except Exception:
                pass
        cls._connections.clear()

    # ── Star Schema Ingestion & Validation ───────────────────────────────────

    @classmethod
    def build_warehouse_from_csv(
        cls,
        csv_path: Union[str, Path],
        dataset_id: str,
        apply_cleaning_rules: bool = False,
    ) -> Dict[str, Any]:
        """
        Validates CSV, creates isolated DuckDB file, loads staging,
        builds star schema, precomputes indices and summary metrics.
        """
        t0 = time.time()
        csv_path = Path(csv_path)
        if not csv_path.exists():
            raise FileNotFoundError(f"Source CSV file not found: {csv_path}")

        db_path = cls.get_db_path(dataset_id)
        if db_path.exists():
            try:
                db_path.unlink()
            except Exception:
                pass

        # Connect read-write to create tables
        con = duckdb.connect(str(db_path), read_only=False)

        try:
            # 1. Inspect headers case-insensitively
            sample_df = con.execute(
                f"SELECT * FROM read_csv('{csv_path.as_posix()}', header=true, auto_detect=true) LIMIT 10"
            ).df()
            col_map = {col.lower().strip().replace(" ", "_"): col for col in sample_df.columns}

            # Map aliases according to spec
            def find_col(aliases: List[str]) -> Optional[str]:
                for a in aliases:
                    clean_a = a.lower().strip().replace(" ", "_")
                    if clean_a in col_map:
                        return col_map[clean_a]
                return None

            inv_col = find_col(["invoice_no", "invoice", "invoiceno"])
            stock_col = find_col(["stock_code", "stockcode", "code"])
            desc_col = find_col(["description", "desc", "product"])
            qty_col = find_col(["quantity", "qty"])
            date_col = find_col(["invoice_date", "invoicedate", "date"])
            price_col = find_col(["unit_price", "price", "unitprice"])
            cust_col = find_col(["customer_id", "customer id", "customerid"])
            country_col = find_col(["country", "region", "geography"])

            required_missing = []
            if not inv_col: required_missing.append("invoice_no (or Invoice)")
            if not stock_col: required_missing.append("stock_code (or StockCode)")
            if not qty_col: required_missing.append("quantity (or Quantity)")
            if not date_col: required_missing.append("invoice_date (or InvoiceDate)")
            if not price_col: required_missing.append("unit_price (or Price)")
            if not country_col: required_missing.append("country (or Country)")

            if required_missing:
                raise ValueError(f"Missing required columns in CSV: {', '.join(required_missing)}")

            cust_expr = f'CAST("{cust_col}" AS VARCHAR)' if cust_col else "NULL"
            desc_expr = f'CAST("{desc_col}" AS VARCHAR)' if desc_col else "'Unknown Product'"

            # 2. Create raw staging table
            con.execute(f"""
                CREATE TABLE raw_staging AS
                SELECT
                    CAST("{inv_col}" AS VARCHAR) as invoice_no,
                    CAST("{stock_col}" AS VARCHAR) as stock_code,
                    {desc_expr} as description,
                    TRY_CAST("{qty_col}" AS INTEGER) as quantity,
                    TRY_CAST("{date_col}" AS TIMESTAMP) as invoice_date,
                    TRY_CAST("{price_col}" AS DECIMAL(12,2)) as unit_price,
                    {cust_expr} as customer_id,
                    CAST("{country_col}" AS VARCHAR) as country
                FROM read_csv('{csv_path.as_posix()}', header=true, auto_detect=true);
            """)

            # Validation metrics on raw data
            total_read = con.execute("SELECT count(*) FROM raw_staging").fetchone()[0]
            bad_date_count = con.execute("SELECT count(*) FROM raw_staging WHERE invoice_date IS NULL").fetchone()[0]
            bad_num_count = con.execute("SELECT count(*) FROM raw_staging WHERE quantity IS NULL OR unit_price IS NULL").fetchone()[0]
            cancellations_count = con.execute("SELECT count(*) FROM raw_staging WHERE lower(trim(invoice_no)) LIKE 'c%'").fetchone()[0]
            non_pos_qty_count = con.execute("SELECT count(*) FROM raw_staging WHERE quantity <= 0").fetchone()[0]
            non_pos_price_count = con.execute("SELECT count(*) FROM raw_staging WHERE unit_price <= 0").fetchone()[0]
            missing_cust_count = con.execute("SELECT count(*) FROM raw_staging WHERE customer_id IS NULL OR trim(customer_id) = ''").fetchone()[0]

            # 3. Create cleaned/filtered staging table
            where_clauses = ["invoice_date IS NOT NULL", "quantity IS NOT NULL", "unit_price IS NOT NULL"]
            if apply_cleaning_rules:
                where_clauses.append("lower(trim(invoice_no)) NOT LIKE 'c%'")
                where_clauses.append("quantity > 0")
                where_clauses.append("unit_price > 0")
                where_clauses.append("customer_id IS NOT NULL AND trim(customer_id) != ''")

            filter_sql = " AND ".join(where_clauses)
            con.execute(f"""
                CREATE TABLE staging AS
                SELECT
                    trim(invoice_no) as invoice_no,
                    trim(stock_code) as stock_code,
                    trim(description) as description,
                    quantity,
                    invoice_date,
                    unit_price,
                    trim(customer_id) as customer_id,
                    trim(country) as country,
                    CAST(quantity * unit_price AS DECIMAL(12,2)) as total_revenue,
                    CAST(strftime(invoice_date, '%Y') AS INTEGER) as year,
                    CAST(strftime(invoice_date, '%m') AS INTEGER) as month,
                    strftime(invoice_date, '%B') as month_name,
                    CAST(ceil(CAST(strftime(invoice_date, '%m') AS INTEGER) / 3.0) AS INTEGER) as quarter,
                    CAST(strftime(invoice_date, '%d') AS INTEGER) as day,
                    strftime(invoice_date, '%A') as day_of_week
                FROM raw_staging
                WHERE {filter_sql};
            """)

            rows_loaded = con.execute("SELECT count(*) FROM staging").fetchone()[0]

            # 4. Build Star Schema: dim_date
            con.execute("""
                CREATE TABLE dim_date AS
                SELECT DISTINCT
                    CAST(strftime(invoice_date, '%Y%m%d') AS INTEGER) as date_key,
                    CAST(invoice_date AS DATE) as full_date,
                    day, month, month_name, quarter, year, day_of_week,
                    CASE WHEN day_of_week IN ('Saturday', 'Sunday') THEN true ELSE false END as is_weekend
                FROM staging;
            """)

            # dim_geography
            con.execute("""
                CREATE TABLE dim_geography AS
                SELECT ROW_NUMBER() OVER (ORDER BY country) as geography_key, country
                FROM (SELECT DISTINCT country FROM staging WHERE country IS NOT NULL);
            """)

            # dim_customer
            con.execute("""
                CREATE TABLE dim_customer AS
                SELECT ROW_NUMBER() OVER (ORDER BY customer_id) as customer_key, customer_id
                FROM (SELECT DISTINCT customer_id FROM staging WHERE customer_id IS NOT NULL AND customer_id != '');
            """)

            # dim_product: most frequent non-empty description for each stock_code
            con.execute("""
                CREATE TABLE dim_product AS
                WITH desc_ranks AS (
                    SELECT 
                        stock_code,
                        description,
                        count(*) as cnt,
                        ROW_NUMBER() OVER (
                            PARTITION BY stock_code 
                            ORDER BY count(*) DESC, description ASC
                        ) as rk
                    FROM staging
                    WHERE description IS NOT NULL AND trim(description) != ''
                    GROUP BY stock_code, description
                )
                SELECT 
                    ROW_NUMBER() OVER (ORDER BY stock_code) as product_key,
                    stock_code,
                    description as product_description
                FROM desc_ranks
                WHERE rk = 1;
            """)

            # fact_sales
            con.execute("""
                CREATE TABLE fact_sales AS
                SELECT 
                    ROW_NUMBER() OVER () as sales_key,
                    ROW_NUMBER() OVER () as source_line_id,
                    s.invoice_no,
                    d.date_key,
                    p.product_key,
                    c.customer_key,
                    g.geography_key,
                    s.invoice_date,
                    s.quantity,
                    s.unit_price,
                    s.total_revenue
                FROM staging s
                JOIN dim_date d ON d.date_key = CAST(strftime(s.invoice_date, '%Y%m%d') AS INTEGER)
                JOIN dim_geography g ON g.country = s.country
                LEFT JOIN dim_customer c ON c.customer_id = s.customer_id
                JOIN dim_product p ON p.stock_code = s.stock_code;
            """)

            # Drop temporary raw_staging table to conserve disk space
            con.execute("DROP TABLE raw_staging;")

            # 5. Compute Validation Summary & Metadata
            summary = con.execute("""
                SELECT 
                    count(*) as fact_rows,
                    min(d.full_date) as date_from,
                    max(d.full_date) as date_to,
                    count(distinct g.country) as countries_count,
                    count(distinct p.stock_code) as products_count,
                    count(distinct c.customer_id) as customers_count,
                    count(distinct f.invoice_no) as invoices_count,
                    sum(f.total_revenue) as total_rev
                FROM fact_sales f
                JOIN dim_date d ON f.date_key = d.date_key
                JOIN dim_geography g ON f.geography_key = g.geography_key
                LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
                JOIN dim_product p ON f.product_key = p.product_key;
            """).fetchone()

            tot_rev = summary[7] or Decimal("0.00")
            tot_rev_str = f"{tot_rev:.2f}"

            elapsed = round(time.time() - t0, 3)

            validation_report = {
                "dataset_id": dataset_id,
                "file_name": csv_path.name,
                "rows_read": total_read,
                "rows_loaded": rows_loaded,
                "rows_rejected": total_read - rows_loaded,
                "date_range": {
                    "from": str(summary[1]),
                    "to": str(summary[2]),
                },
                "metrics": {
                    "countries_count": summary[3],
                    "products_count": summary[4],
                    "customers_count": summary[5],
                    "invoices_count": summary[6],
                    "total_revenue": tot_rev_str,
                },
                "data_quality_warnings": {
                    "bad_date_rows": bad_date_count,
                    "bad_numeric_rows": bad_num_count,
                    "cancellations": cancellations_count,
                    "non_positive_quantity": non_pos_qty_count,
                    "non_positive_price": non_pos_price_count,
                    "missing_customer_id": missing_cust_count,
                },
                "cleaning_applied": apply_cleaning_rules,
                "elapsed_seconds": elapsed,
            }

            return validation_report

        finally:
            con.close()


# ─── OLAP Query Execution Engine ─────────────────────────────────────────────

class DuckDBOlapEngine:
    """Executes multidimensional OLAP operations with pure ANSI SQL on DuckDB."""

    @classmethod
    def get_filter_options(cls, dataset_id: str) -> Dict[str, Any]:
        """Returns distinct filter values and time grains dynamically from the dataset."""
        con = DuckDBWarehouse.get_connection(dataset_id, read_only=True)
        try:
            years = [int(r[0]) for r in con.execute("SELECT DISTINCT year FROM dim_date ORDER BY year").fetchall()]
            quarters = [int(r[0]) for r in con.execute("SELECT DISTINCT quarter FROM dim_date ORDER BY quarter").fetchall()]
            months = [int(r[0]) for r in con.execute("SELECT DISTINCT month FROM dim_date ORDER BY month").fetchall()]
            countries = [str(r[0]) for r in con.execute("SELECT country FROM dim_geography ORDER BY country").fetchall()]
            
            top_products = con.execute("""
                SELECT p.stock_code, p.product_description, sum(f.total_revenue) as rev
                FROM fact_sales f
                JOIN dim_product p ON f.product_key = p.product_key
                GROUP BY p.stock_code, p.product_description
                ORDER BY rev DESC
                LIMIT 50;
            """).fetchall()

            date_bounds = con.execute("SELECT min(full_date), max(full_date) FROM dim_date").fetchone()

            return {
                "dataset_id": dataset_id,
                "years": years,
                "quarters": quarters,
                "months": months,
                "countries": countries,
                "top_products": [
                    {"stock_code": r[0], "description": r[1], "revenue": f"{r[2]:.2f}"}
                    for r in top_products
                ],
                "date_from": str(date_bounds[0]) if date_bounds[0] else "",
                "date_to": str(date_bounds[1]) if date_bounds[1] else "",
            }
        finally:
            con.close()

    @classmethod
    def get_kpis(cls, dataset_id: str) -> Dict[str, Any]:
        """Returns grand totals directly from fact_sales."""
        con = DuckDBWarehouse.get_connection(dataset_id, read_only=True)
        try:
            row = con.execute("""
                SELECT 
                    count(*) as row_count,
                    count(distinct invoice_no) as invoices,
                    sum(quantity) as quantity,
                    sum(total_revenue) as total_rev
                FROM fact_sales;
            """).fetchone()

            tot_rev = row[3] or Decimal("0.00")
            return {
                "dataset_id": dataset_id,
                "row_count": row[0],
                "invoices": row[1],
                "total_invoices": row[1],
                "quantity": int(row[2] or 0),
                "total_quantity": int(row[2] or 0),
                "total_revenue": float(tot_rev),
                "grand_total_revenue": f"{tot_rev:.2f}",
            }
        finally:
            con.close()

    @classmethod
    def query(cls, state: OlapState) -> Dict[str, Any]:
        """
        Main multidimensional query executor.
        Executes real ANSI SQL with GROUP BY ROLLUP / CUBE / GROUPING SETS.
        """
        t0 = time.time()
        dataset_id = state.dataset_id or "online_retail_ii"
        con = DuckDBWarehouse.get_connection(dataset_id, read_only=True)

        try:
            # 1. Resolve Dimension Expressions and Hierarchies
            time_level = state.levels.time.lower()
            if time_level == "all":
                time_expr = "'All Time'"
                time_col_name = "time_dim"
            elif time_level == "year":
                time_expr = "CAST(d.year AS VARCHAR)"
                time_col_name = "time_dim"
            elif time_level == "quarter":
                time_expr = "CONCAT(CAST(d.year AS VARCHAR), '-Q', CAST(d.quarter AS VARCHAR))"
                time_col_name = "time_dim"
            elif time_level == "month":
                time_expr = "CONCAT(CAST(d.year AS VARCHAR), '-', LPAD(CAST(d.month AS VARCHAR), 2, '0'))"
                time_col_name = "time_dim"
            elif time_level == "day":
                time_expr = "strftime(d.full_date, '%Y-%m-%d')"
                time_col_name = "time_dim"
            else:
                time_expr = "CAST(d.year AS VARCHAR)"
                time_col_name = "time_dim"

            geo_level = state.levels.geo.lower()
            if geo_level == "all":
                geo_expr = "'All Countries'"
            else:
                geo_expr = "g.country"

            prod_level = state.levels.product.lower()
            if prod_level == "all":
                prod_expr = "'All Products'"
            else:
                prod_expr = "p.stock_code"

            # Measure Expression
            measure = state.measure.lower()
            if measure == "quantity":
                meas_sql = "SUM(f.quantity)"
            elif measure == "invoices":
                meas_sql = "COUNT(DISTINCT f.invoice_no)"
            else:
                meas_sql = "SUM(f.total_revenue)"

            # Where filter clauses
            where_conditions = []
            if state.filters.time:
                # e.g. year filters or quarters
                escaped = [f"'{t}'" for t in state.filters.time]
                where_conditions.append(f"{time_expr} IN ({', '.join(escaped)})")

            if state.filters.geo:
                escaped = [f"'{g}'" for g in state.filters.geo]
                where_conditions.append(f"g.country IN ({', '.join(escaped)})")

            if state.filters.product:
                escaped = [f"'{p}'" for p in state.filters.product]
                where_conditions.append(f"p.stock_code IN ({', '.join(escaped)})")

            if state.filters.customers:
                escaped = [f"'{c}'" for c in state.filters.customers]
                where_conditions.append(f"c.customer_id IN ({', '.join(escaped)})")

            if state.filters.exclude_service_codes:
                service_codes = "('POST', 'D', 'M', 'BANK CHARGES', 'AMAZON FEE', 'MANUAL', 'CRUK', 'PADS', 'DOT', 'S', 'ADJUST')"
                where_conditions.append(f"upper(trim(p.stock_code)) NOT IN {service_codes}")

            where_sql = ("WHERE " + " AND ".join(where_conditions)) if where_conditions else ""

            # 2. Determine top N members per axis
            # Top Time members
            time_members_sql = f"""
                SELECT {time_expr} as member, {meas_sql} as sort_metric
                FROM fact_sales f
                JOIN dim_date d ON f.date_key = d.date_key
                JOIN dim_geography g ON f.geography_key = g.geography_key
                JOIN dim_product p ON f.product_key = p.product_key
                LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
                {where_sql}
                GROUP BY 1
                ORDER BY member ASC
                LIMIT {state.topN};
            """
            time_rows = con.execute(time_members_sql).fetchall()
            time_members = [str(r[0]) for r in time_rows]

            # Top Geo members
            geo_members_sql = f"""
                SELECT {geo_expr} as member, {meas_sql} as sort_metric
                FROM fact_sales f
                JOIN dim_date d ON f.date_key = d.date_key
                JOIN dim_geography g ON f.geography_key = g.geography_key
                JOIN dim_product p ON f.product_key = p.product_key
                LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
                {where_sql}
                GROUP BY 1
                ORDER BY sort_metric DESC
                LIMIT {state.topN};
            """
            geo_rows = con.execute(geo_members_sql).fetchall()
            geo_members = [str(r[0]) for r in geo_rows]

            # Top Product members
            prod_members_sql = f"""
                SELECT {prod_expr} as member, min(p.product_description) as desc, {meas_sql} as sort_metric
                FROM fact_sales f
                JOIN dim_date d ON f.date_key = d.date_key
                JOIN dim_geography g ON f.geography_key = g.geography_key
                JOIN dim_product p ON f.product_key = p.product_key
                LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
                {where_sql}
                GROUP BY 1
                ORDER BY sort_metric DESC
                LIMIT {state.topN};
            """
            prod_rows = con.execute(prod_members_sql).fetchall()
            prod_members = [str(r[0]) for r in prod_rows]
            prod_desc_map = {str(r[0]): str(r[1]) for r in prod_rows}

            # Map axis order
            axis_defs = {
                "time": {"expr": time_expr, "members": time_members},
                "geo": {"expr": geo_expr, "members": geo_members},
                "product": {"expr": prod_expr, "members": prod_members},
            }

            a1_name = state.axisOrder[0] if len(state.axisOrder) > 0 else "time"
            a2_name = state.axisOrder[1] if len(state.axisOrder) > 1 else "geo"
            a3_name = state.axisOrder[2] if len(state.axisOrder) > 2 else "product"

            # Filter dataset to only visible members for bounded cube query
            t_in = ", ".join([f"'{m}'" for m in time_members]) or "''"
            g_in = ", ".join([f"'{m}'" for m in geo_members]) or "''"
            p_in = ", ".join([f"'{m}'" for m in prod_members]) or "''"

            cube_where = [
                f"{time_expr} IN ({t_in})",
                f"{geo_expr} IN ({g_in})",
                f"{prod_expr} IN ({p_in})",
            ]
            if state.filters.customers:
                escaped = [f"'{c}'" for c in state.filters.customers]
                cube_where.append(f"c.customer_id IN ({', '.join(escaped)})")
            if state.filters.exclude_service_codes:
                service_codes = "('POST', 'D', 'M', 'BANK CHARGES', 'AMAZON FEE', 'MANUAL', 'CRUK', 'PADS', 'DOT', 'S', 'ADJUST')"
                cube_where.append(f"upper(trim(p.stock_code)) NOT IN {service_codes}")

            final_where_sql = "WHERE " + " AND ".join(cube_where)

            # 3. Formulate SQL Query
            if state.showTotals:
                # ANSI SQL CUBE
                sql_query = f"""
                    SELECT 
                        {time_expr} as dim_time,
                        {geo_expr} as dim_geo,
                        {prod_expr} as dim_prod,
                        GROUPING({time_expr}) as g_time,
                        GROUPING({geo_expr}) as g_geo,
                        GROUPING({prod_expr}) as g_prod,
                        SUM(f.total_revenue) as revenue,
                        SUM(f.quantity) as quantity,
                        COUNT(DISTINCT f.invoice_no) as invoices
                    FROM fact_sales f
                    JOIN dim_date d ON f.date_key = d.date_key
                    JOIN dim_geography g ON f.geography_key = g.geography_key
                    JOIN dim_product p ON f.product_key = p.product_key
                    LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
                    {final_where_sql}
                    GROUP BY CUBE ({time_expr}, {geo_expr}, {prod_expr})
                    ORDER BY g_time, g_geo, g_prod, revenue DESC;
                """
            else:
                # Standard base group by
                sql_query = f"""
                    SELECT 
                        {time_expr} as dim_time,
                        {geo_expr} as dim_geo,
                        {prod_expr} as dim_prod,
                        0 as g_time,
                        0 as g_geo,
                        0 as g_prod,
                        SUM(f.total_revenue) as revenue,
                        SUM(f.quantity) as quantity,
                        COUNT(DISTINCT f.invoice_no) as invoices
                    FROM fact_sales f
                    JOIN dim_date d ON f.date_key = d.date_key
                    JOIN dim_geography g ON f.geography_key = g.geography_key
                    JOIN dim_product p ON f.product_key = p.product_key
                    LEFT JOIN dim_customer c ON f.customer_key = c.customer_key
                    {final_where_sql}
                    GROUP BY {time_expr}, {geo_expr}, {prod_expr}
                    ORDER BY revenue DESC;
                """

            results = con.execute(sql_query).fetchall()

            # Index results by (time, geo, prod, g_time, g_geo, g_prod)
            data_map: Dict[Tuple[str, str, str, int, int, int], Tuple[Decimal, int, int]] = {}
            for r in results:
                t_val = str(r[0]) if r[0] is not None else "__ALL__"
                g_val = str(r[1]) if r[1] is not None else "__ALL__"
                p_val = str(r[2]) if r[2] is not None else "__ALL__"
                g_t = int(r[3])
                g_g = int(r[4])
                g_p = int(r[5])
                rev = r[6] if r[6] is not None else Decimal("0.00")
                qty = int(r[7]) if r[7] is not None else 0
                inv = int(r[8]) if r[8] is not None else 0
                data_map[(t_val, g_val, p_val, g_t, g_g, g_p)] = (rev, qty, inv)

            # 4. Construct Cells Grid
            cells = []

            # A) Base grid cells (cross product of visible members)
            for tm in time_members:
                for gm in geo_members:
                    for pm in prod_members:
                        key = (tm, gm, pm, 0, 0, 0)
                        if key in data_map:
                            rev, qty, inv = data_map[key]
                            is_empty = False
                        else:
                            rev, qty, inv = Decimal("0.00"), 0, 0
                            is_empty = True

                        cell_id = f"time:{tm}_geo:{gm}_prod:{pm}"
                        cells.append({
                            "id": cell_id,
                            "coords": {
                                "time": tm,
                                "geo": gm,
                                "product": pm,
                            },
                            "revenue": f"{rev:.2f}",
                            "quantity": qty,
                            "invoices": inv,
                            "grouping": {"time": 0, "geo": 0, "product": 0},
                            "is_empty": is_empty,
                        })

            # B) If showTotals, add CUBE subtotal slabs & grand total
            if state.showTotals:
                for key, (rev, qty, inv) in data_map.items():
                    t_val, g_val, p_val, g_t, g_g, g_p = key
                    # Skip base cells already added
                    if g_t == 0 and g_g == 0 and g_p == 0:
                        continue

                    cell_id = f"total_t:{t_val}_g:{g_val}_p:{p_val}"
                    cells.append({
                        "id": cell_id,
                        "coords": {
                            "time": t_val,
                            "geo": g_val,
                            "product": p_val,
                        },
                        "revenue": f"{rev:.2f}",
                        "quantity": qty,
                        "invoices": inv,
                        "grouping": {"time": g_t, "geo": g_g, "product": g_p},
                        "is_empty": False,
                    })

            # 5. Grand Totals & Integrity Check
            # Invariant check: base table grand total
            base_totals = con.execute("SELECT sum(total_revenue), count(*), count(distinct invoice_no) FROM fact_sales").fetchone()
            base_gt = base_totals[0] or Decimal("0.00")
            row_count = base_totals[1]

            # Invariant check: ROLLUP grand total
            rollup_gt_row = con.execute("""
                SELECT sum(total_revenue)
                FROM fact_sales f
                JOIN dim_date d ON f.date_key = d.date_key
                GROUP BY ROLLUP (d.year)
                HAVING GROUPING(d.year) = 1;
            """).fetchone()
            rollup_gt = rollup_gt_row[0] if rollup_gt_row else base_gt

            # Invariant check: ANSI SQL CUBE () grouping set grand total
            cube_gt_row = con.execute("""
                SELECT sum(total_revenue)
                FROM fact_sales f
                GROUP BY GROUPING SETS (());
            """).fetchone()
            cube_gt = cube_gt_row[0] if cube_gt_row else base_gt

            # Compare integer pence (no float drift)
            pence_base = int(round(Decimal(str(base_gt)) * 100))
            pence_rollup = int(round(Decimal(str(rollup_gt)) * 100))
            pence_cube = int(round(Decimal(str(cube_gt)) * 100))
            integrity_match = (pence_base == pence_rollup == pence_cube)

            elapsed_ms = round((time.time() - t0) * 1000, 2)

            # Build structured axes response
            axes_resp = {
                "time": [
                    {
                        "key": m,
                        "label": m,
                        "level": time_level,
                        "parent_key": None,
                        "children_count": 0,
                    }
                    for m in time_members
                ],
                "geo": [
                    {
                        "key": m,
                        "label": m,
                        "level": geo_level,
                        "parent_key": None,
                        "children_count": 0,
                    }
                    for m in geo_members
                ],
                "product": [
                    {
                        "key": m,
                        "label": f"{m} — {prod_desc_map.get(m, '')[:20]}" if prod_desc_map.get(m) else m,
                        "description": prod_desc_map.get(m, ""),
                        "level": prod_level,
                        "parent_key": None,
                        "children_count": 0,
                    }
                    for m in prod_members
                ],
            }

            return {
                "axes": axes_resp,
                "cells": cells,
                "totals": {
                    "grand_total": f"{base_gt:.2f}",
                    "row_count": row_count,
                    "cell_count": len(cells),
                    "integrity_check": {
                        "base_table_total": f"{base_gt:.2f}",
                        "rollup_total": f"{rollup_gt:.2f}",
                        "cube_total": f"{cube_gt:.2f}",
                        "pence_match": integrity_match,
                    },
                },
                "sql": sql_query.strip(),
                "meta": {
                    "op": state.focus.kind if state.focus.kind != "none" else "query",
                    "elapsed_ms": elapsed_ms,
                    "dataset_id": dataset_id,
                    "axisOrder": state.axisOrder,
                },
            }

        finally:
            con.close()


# ─── Pure State Transformation Operations ────────────────────────────────────

def op_rollup(state: OlapState, axis: str = "time") -> OlapState:
    """Climbs the hierarchy one level up for the chosen axis."""
    s = state.model_copy(deep=True)
    if axis == "time":
        hierarchy = ["day", "month", "quarter", "year", "all"]
        curr = s.levels.time.lower()
        if curr in hierarchy:
            idx = hierarchy.index(curr)
            if idx < len(hierarchy) - 1:
                s.levels.time = hierarchy[idx + 1]
        s.filters.time = []
    elif axis == "geo":
        s.levels.geo = "all"
        s.filters.geo = []
    elif axis == "product":
        s.levels.product = "all"
        s.filters.product = []
    s.focus = OlapFocus(kind="rollup", axis=axis)
    return s


def op_drilldown(state: OlapState, axis: str = "time", member: Optional[str] = None) -> OlapState:
    """Descends the hierarchy one level down for the chosen axis and member."""
    s = state.model_copy(deep=True)
    if axis == "time":
        hierarchy = ["all", "year", "quarter", "month", "day"]
        curr = s.levels.time.lower()
        if curr in hierarchy:
            idx = hierarchy.index(curr)
            if idx < len(hierarchy) - 1:
                next_lvl = hierarchy[idx + 1]
                s.levels.time = next_lvl
                if member:
                    s.filters.time = [member]
    elif axis == "geo":
        s.levels.geo = "country"
        if member:
            s.filters.geo = [member]
    elif axis == "product":
        s.levels.product = "product"
        if member:
            s.filters.product = [member]
    s.focus = OlapFocus(kind="drilldown", axis=axis, value=member)
    return s


def op_slice(state: OlapState, axis: str, value: str) -> OlapState:
    """
    Fixes ONE dimension to ONE value.
    The sliced dimension leaves the active 3D coordinates, leaving a 2D plane.
    """
    s = state.model_copy(deep=True)
    if axis == "time":
        s.filters.time = [value]
    elif axis == "geo":
        s.filters.geo = [value]
    elif axis == "product":
        s.filters.product = [value]
    s.focus = OlapFocus(kind="slice", axis=axis, value=value)
    return s


def op_dice(state: OlapState, filters: Dict[str, List[str]]) -> OlapState:
    """Restricts multiple dimensions to subsets of values."""
    s = state.model_copy(deep=True)
    if "time" in filters:
        s.filters.time = filters["time"]
    if "geo" in filters:
        s.filters.geo = filters["geo"]
    if "product" in filters:
        s.filters.product = filters["product"]
    s.focus = OlapFocus(kind="dice", axes=filters)
    return s


def op_pivot(state: OlapState, swap: Optional[Tuple[str, str]] = None) -> OlapState:
    """Rotates axisOrder (swaps two axes or rotates all three)."""
    s = state.model_copy(deep=True)
    curr = list(s.axisOrder)
    if swap and len(swap) == 2:
        a, b = swap
        if a in curr and b in curr:
            i, j = curr.index(a), curr.index(b)
            curr[i], curr[j] = curr[j], curr[i]
    else:
        # Rotate 1 step
        curr = curr[1:] + curr[:1]
    s.axisOrder = curr
    s.focus = OlapFocus(kind="pivot")
    return s


def op_cube_toggle(state: OlapState) -> OlapState:
    """Toggles CUBE mode with all subtotal and grand total grouping sets."""
    s = state.model_copy(deep=True)
    s.showTotals = not s.showTotals
    s.focus = OlapFocus(kind="cube" if s.showTotals else "none")
    return s
