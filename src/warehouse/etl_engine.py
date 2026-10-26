"""
Phase 6: Star Schema ETL Engine for Smart Retail Intelligence Engine.

Performs idempotent bulk ETL from a cleaned Pandas DataFrame into the
Supabase PostgreSQL star schema (dim_date, dim_customer, dim_product,
dim_geography, fact_sales) using the supabase-py REST client.

Architecture:
  - Dimension upsert: INSERT ... ON CONFLICT (natural_key) DO NOTHING
    implemented by Supabase upsert(on_conflict=...) with ignore_duplicates=True.
  - After dimension upserts, performs SELECT to retrieve surrogate PKs.
  - Builds fact rows with resolved surrogate FKs.
  - Loads fact rows in configurable batch sizes to respect API rate limits.
  - All operations are idempotent: re-running the ETL with the same data
    produces no duplicate rows and no data mutations.
  - Returns a detailed audit report for the API layer and tests.
"""

from __future__ import annotations

import math
from datetime import datetime, date
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from src.config import settings, get_supabase_client


# ─── Calendar helper ──────────────────────────────────────────────────────────

_MONTH_NAMES = [
    "", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _build_dim_date_row(d: date) -> Dict[str, Any]:
    """Constructs a dim_date row dict for a given Python date."""
    dow = d.weekday()  # 0=Monday
    return {
        "full_date": d.isoformat(),
        "day_of_week": dow,
        "day_name": _DAY_NAMES[dow],
        "day_of_month": d.day,
        "week_of_year": d.isocalendar()[1],
        "month_number": d.month,
        "month_name": _MONTH_NAMES[d.month],
        "quarter": math.ceil(d.month / 3),
        "year": d.year,
        "is_weekend": dow >= 5,
    }


# ─── ETL Engine ──────────────────────────────────────────────────────────────

class StarSchemaETL:
    """
    Idempotent bulk ETL loader from a cleaned retail DataFrame into the
    Supabase PostgreSQL star schema.

    Usage:
        etl = StarSchemaETL(df, dataset_id="online_retail_ii")
        report = etl.run()
    """

    # Expected column names in the cleaned DataFrame (canonical retail names)
    COL_DATE = "invoice_date"
    COL_INVOICE = "invoice_no"
    COL_CUSTOMER = "customer_id"
    COL_STOCK = "stock_code"
    COL_DESC = "description"
    COL_QTY = "quantity"
    COL_PRICE = "unit_price"
    COL_REVENUE = "total_revenue"
    COL_COUNTRY = "country"

    def __init__(
        self,
        df: pd.DataFrame,
        dataset_id: str = "unknown",
        batch_size: Optional[int] = None,
    ):
        self.df = df.copy()
        self.dataset_id = dataset_id
        self.batch_size = batch_size or settings.ETL_BATCH_SIZE
        self._client = None  # lazy init

    # ── Internal: Supabase client ─────────────────────────────────────────────

    def _get_client(self):
        """Returns the supabase-py client, raising ConnectionError if not configured."""
        if self._client is None:
            self._client = get_supabase_client(use_service_role=True)
        if self._client is None:
            raise ConnectionError(
                "Supabase client is not configured. "
                "Ensure SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are set in your .env file."
            )
        return self._client

    # ── Internal: DataFrame preparation ──────────────────────────────────────

    def _prepare_df(self) -> pd.DataFrame:
        """
        Validates and normalises the source DataFrame for ETL.
        Returns a normalised working copy with all required columns present.
        """
        df = self.df.copy()

        # Normalise column names
        df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]

        # Resolve date column
        date_col = None
        for candidate in [self.COL_DATE, "invoicedate", "date", "trans_date", "transaction_date"]:
            if candidate in df.columns:
                date_col = candidate
                break
        if date_col is None:
            raise ValueError("No date column found in DataFrame for ETL.")
        if date_col != self.COL_DATE:
            df = df.rename(columns={date_col: self.COL_DATE})

        # Parse dates
        df[self.COL_DATE] = pd.to_datetime(df[self.COL_DATE], errors="coerce")
        df = df.dropna(subset=[self.COL_DATE])

        # Resolve other required columns with sensible fallbacks
        col_map = {
            self.COL_INVOICE: ["invoiceno", "invoice", "transaction_id", "order_id"],
            self.COL_STOCK:   ["stockcode", "stock_code", "sku", "product_id", "product_name", "description"],
            self.COL_QTY:     ["qty", "units", "units_sold"],
            self.COL_PRICE:   ["unitprice", "price", "sale_price", "revenue_inr"],
        }
        for canonical, aliases in col_map.items():
            if canonical not in df.columns:
                for alias in aliases:
                    if alias in df.columns:
                        df = df.rename(columns={alias: canonical})
                        break

        # Compute TotalRevenue if missing
        if self.COL_REVENUE not in df.columns:
            if self.COL_QTY in df.columns and self.COL_PRICE in df.columns:
                df[self.COL_REVENUE] = (
                    pd.to_numeric(df[self.COL_QTY], errors="coerce").fillna(0) *
                    pd.to_numeric(df[self.COL_PRICE], errors="coerce").fillna(0)
                )
            else:
                df[self.COL_REVENUE] = 0.0

        # Fill optional columns
        if self.COL_CUSTOMER not in df.columns:
            df[self.COL_CUSTOMER] = "GUEST"
        if self.COL_COUNTRY not in df.columns:
            df[self.COL_COUNTRY] = "Unknown"
        if self.COL_DESC not in df.columns:
            df[self.COL_DESC] = df.get(self.COL_STOCK, pd.Series(["Unknown"] * len(df)))

        # Ensure string type for key columns. Missing values are mapped *before* the
        # string cast so they never become the literal strings "None" / "nan".
        for col in [self.COL_INVOICE, self.COL_CUSTOMER, self.COL_STOCK, self.COL_COUNTRY]:
            df[col] = df[col].where(df[col].notna(), "").astype(str).str.strip()
        df[self.COL_CUSTOMER] = df[self.COL_CUSTOMER].replace({"nan": "GUEST", "": "GUEST"})
        df[self.COL_COUNTRY] = df[self.COL_COUNTRY].replace({"nan": "Unknown", "": "Unknown"})

        # Numeric coercion
        df[self.COL_QTY] = pd.to_numeric(df.get(self.COL_QTY, 1), errors="coerce").fillna(1)
        df[self.COL_PRICE] = pd.to_numeric(df.get(self.COL_PRICE, 0), errors="coerce").fillna(0)
        df[self.COL_REVENUE] = pd.to_numeric(df[self.COL_REVENUE], errors="coerce").fillna(0)

        # Drop rows with any remaining NaNs in critical columns
        df = df.dropna(subset=[self.COL_DATE, self.COL_INVOICE, self.COL_STOCK])

        return df

    # ── Internal: dimension loaders ───────────────────────────────────────────

    def _upsert_dim_date(self, client, dates: List[date]) -> Dict[str, int]:
        """Upserts unique dates into dim_date; returns {date_str: date_key}."""
        rows = [_build_dim_date_row(d) for d in dates]
        client.table("dim_date").upsert(rows, on_conflict="full_date", ignore_duplicates=True).execute()
        # Fetch PKs
        date_strs = [d.isoformat() for d in dates]
        result = client.table("dim_date").select("date_key,full_date").in_("full_date", date_strs).execute()
        return {row["full_date"]: row["date_key"] for row in result.data}

    def _upsert_dim_customer(self, client, customers: List[str]) -> Dict[str, int]:
        """Upserts customer records into dim_customer; returns {customer_id: customer_key}."""
        rows = [
            {
                "customer_id": cid,
                "is_guest": cid.upper() in ("GUEST", "NAN", ""),
            }
            for cid in customers
        ]
        client.table("dim_customer").upsert(rows, on_conflict="customer_id", ignore_duplicates=True).execute()
        result = client.table("dim_customer").select("customer_key,customer_id").in_("customer_id", list(customers)).execute()
        return {row["customer_id"]: row["customer_key"] for row in result.data}

    def _upsert_dim_product(self, client, products: List[Tuple[str, str]]) -> Dict[str, int]:
        """
        Upserts (stock_code, description) pairs into dim_product.
        Returns {stock_code: product_key}.
        """
        rows = [{"stock_code": sc, "description": desc} for sc, desc in products]
        client.table("dim_product").upsert(rows, on_conflict="stock_code", ignore_duplicates=True).execute()
        codes = [sc for sc, _ in products]
        result = client.table("dim_product").select("product_key,stock_code").in_("stock_code", codes).execute()
        return {row["stock_code"]: row["product_key"] for row in result.data}

    def _upsert_dim_geography(self, client, countries: List[str]) -> Dict[str, int]:
        """Upserts countries into dim_geography; returns {country: geography_key}."""
        rows = [{"country": c} for c in countries]
        client.table("dim_geography").upsert(rows, on_conflict="country", ignore_duplicates=True).execute()
        result = client.table("dim_geography").select("geography_key,country").in_("country", list(countries)).execute()
        return {row["country"]: row["geography_key"] for row in result.data}

    # ── Internal: fact loader ─────────────────────────────────────────────────

    def _load_fact_sales(
        self,
        client,
        df: pd.DataFrame,
        date_map: Dict[str, int],
        customer_map: Dict[str, int],
        product_map: Dict[str, int],
        geo_map: Dict[str, int],
    ) -> int:
        """Builds and batch-upserts fact_sales rows. Returns count of rows sent."""
        fact_rows = []
        for _, row in df.iterrows():
            date_str = row[self.COL_DATE].date().isoformat()
            d_key = date_map.get(date_str)
            c_key = customer_map.get(str(row[self.COL_CUSTOMER]))
            p_key = product_map.get(str(row[self.COL_STOCK]))
            g_key = geo_map.get(str(row[self.COL_COUNTRY]))

            if any(k is None for k in [d_key, c_key, p_key, g_key]):
                continue  # skip rows where dimension lookup failed

            fact_rows.append({
                "date_key":      d_key,
                "customer_key":  c_key,
                "product_key":   p_key,
                "geography_key": g_key,
                "invoice_no":    str(row[self.COL_INVOICE]),
                "quantity":      float(row[self.COL_QTY]),
                "unit_price":    float(row[self.COL_PRICE]),
                "total_revenue": float(row[self.COL_REVENUE]),
                "dataset_id":    self.dataset_id,
            })

        total_sent = 0
        for i in range(0, len(fact_rows), self.batch_size):
            batch = fact_rows[i: i + self.batch_size]
            client.table("fact_sales").upsert(
                batch,
                on_conflict="invoice_no,product_key,date_key",
                ignore_duplicates=True,
            ).execute()
            total_sent += len(batch)

        return total_sent

    # ── Public: run full ETL ──────────────────────────────────────────────────

    def run(self) -> Dict[str, Any]:
        """
        Executes the full idempotent ETL pipeline:
          1. Prepare and validate DataFrame.
          2. Upsert dim_date, dim_customer, dim_product, dim_geography.
          3. Resolve surrogate keys.
          4. Load fact_sales in batches.

        Returns a structured ETL audit report.
        """
        started_at = datetime.utcnow()
        report: Dict[str, Any] = {
            "status": "PENDING",
            "dataset_id": self.dataset_id,
            "started_at": started_at.isoformat(),
            "completed_at": None,
            "source_rows": len(self.df),
            "etl_steps": [],
            "dimensions_upserted": {},
            "fact_rows_sent": 0,
            "errors": [],
        }

        try:
            client = self._get_client()

            # Step 1: Prepare
            df = self._prepare_df()
            report["source_rows_after_prep"] = len(df)
            report["etl_steps"].append("DataFrame prepared and validated.")

            # Step 2: dim_date
            unique_dates = list({row[self.COL_DATE].date() for _, row in df.iterrows()})
            date_map = self._upsert_dim_date(client, unique_dates)
            report["dimensions_upserted"]["dim_date"] = len(date_map)
            report["etl_steps"].append(f"dim_date: {len(date_map)} unique dates upserted.")

            # Step 3: dim_customer
            unique_customers = list(df[self.COL_CUSTOMER].unique())
            customer_map = self._upsert_dim_customer(client, unique_customers)
            report["dimensions_upserted"]["dim_customer"] = len(customer_map)
            report["etl_steps"].append(f"dim_customer: {len(customer_map)} unique customers upserted.")

            # Step 4: dim_product
            product_pairs = list(
                df.groupby(self.COL_STOCK)[self.COL_DESC]
                .first()
                .reset_index()
                .apply(lambda r: (r[self.COL_STOCK], str(r[self.COL_DESC])), axis=1)
            )
            product_map = self._upsert_dim_product(client, product_pairs)
            report["dimensions_upserted"]["dim_product"] = len(product_map)
            report["etl_steps"].append(f"dim_product: {len(product_map)} unique products upserted.")

            # Step 5: dim_geography
            unique_countries = list(df[self.COL_COUNTRY].unique())
            geo_map = self._upsert_dim_geography(client, unique_countries)
            report["dimensions_upserted"]["dim_geography"] = len(geo_map)
            report["etl_steps"].append(f"dim_geography: {len(geo_map)} unique countries upserted.")

            # Step 6: fact_sales
            fact_count = self._load_fact_sales(client, df, date_map, customer_map, product_map, geo_map)
            report["fact_rows_sent"] = fact_count
            report["etl_steps"].append(f"fact_sales: {fact_count} rows upserted in batches of {self.batch_size}.")

            report["status"] = "SUCCESS"

        except ConnectionError as ce:
            report["status"] = "NOT_CONFIGURED"
            report["errors"].append(str(ce))
        except Exception as exc:
            report["status"] = "FAILED"
            report["errors"].append(str(exc))

        report["completed_at"] = datetime.utcnow().isoformat()
        return report

    # ── Public: schema status check ───────────────────────────────────────────

    @staticmethod
    def check_schema_status() -> Dict[str, Any]:
        """
        Checks whether the star-schema tables exist in Supabase and returns
        row counts for each table. Used by the Phase 7 health/status endpoint.
        """
        client = get_supabase_client(use_service_role=True)
        if client is None:
            return {
                "configured": False,
                "message": "Supabase not configured. Set SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.",
                "tables": {},
            }

        tables = ["dim_date", "dim_customer", "dim_product", "dim_geography", "fact_sales"]
        status: Dict[str, Any] = {"configured": True, "tables": {}}

        for table in tables:
            try:
                res = client.table(table).select("*", count="exact").limit(0).execute()
                status["tables"][table] = {"exists": True, "row_count": res.count}
            except Exception as e:
                status["tables"][table] = {"exists": False, "error": str(e)}

        all_exist = all(v.get("exists") for v in status["tables"].values())
        status["schema_ready"] = all_exist
        status["message"] = (
            "Star schema is fully provisioned and ready for ETL."
            if all_exist
            else "One or more star-schema tables are missing. Run migration 001_star_schema.sql."
        )
        return status
