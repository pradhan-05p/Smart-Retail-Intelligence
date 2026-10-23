"""
Smart Retail Intelligence — Data Preprocessing and Validation Pipeline (Phase 2).
Implements the 11-step reproducible cleaning methodology, pre-flight suitability check,
outlier IQR detection without data loss, feature engineering, and market basket preparation.
"""

from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union, Any, BinaryIO
import json
import numpy as np
import pandas as pd

from src.config import settings
from src.profiling.data_loader import DatasetLoader
from src.profiling.schema_detector import SchemaDetector
from src.profiling.suitability_evaluator import SuitabilityEvaluator, SuitabilityStatus

# Canonical names during cleaning
REQUIRED_COLUMNS = [
    "InvoiceNo", "StockCode", "Description", "Quantity",
    "InvoiceDate", "UnitPrice", "CustomerID", "Country"
]
TEXT_COLUMNS = ["InvoiceNo", "StockCode", "Description", "CustomerID", "Country"]

# Snake_case export mapping for PostgreSQL and analytical warehouse
SNAKE_CASE_MAP = {
    "InvoiceNo": "invoice_no",
    "StockCode": "stock_code",
    "Description": "description",
    "Quantity": "quantity",
    "InvoiceDate": "invoice_date",
    "UnitPrice": "unit_price",
    "CustomerID": "customer_id",
    "Country": "country",
    "TotalRevenue": "total_revenue",
    "Year": "year",
    "Month": "month",
    "MonthName": "month_name",
    "Quarter": "quarter",
    "Day": "day",
    "DayOfWeek": "day_of_week",
    "Hour": "hour",
    "YearMonth": "year_month",
    "Category": "category",
    "City": "city",
}
EXPORT_COLUMNS = list(SNAKE_CASE_MAP.values())

# Non-product service codes to exclude from market basket input only
NON_PRODUCT_CODES = {
    "POST", "DOT", "M", "D", "S", "B", "C2", "BANK CHARGES", "ADJUST",
    "ADJUST2", "AMAZONFEE", "CRUK", "TEST001", "TEST002"
}
NON_PRODUCT_PREFIXES = ("GIFT_",)


class PreprocessingPipeline:
    """Executes the complete retail cleaning, validation, and feature engineering pipeline."""

    def __init__(self):
        self.schema_detector = SchemaDetector()

    def run_pipeline(
        self,
        source: Union[str, Path, BinaryIO],
        sheet_name: Optional[Union[str, int]] = None,
        sample_size: Optional[int] = None,
        filename: Optional[str] = None,
        export_outputs: bool = True,
        cleaned_output_path: Optional[Union[str, Path]] = None,
        basket_output_path: Optional[Union[str, Path]] = None,
    ) -> Dict[str, Any]:
        """
        Executes end-to-end preprocessing with pre-flight suitability verification.
        
        Args:
            source: Dataset path or in-memory file buffer
            sheet_name: Sheet name for Excel inputs (None stacks all sheets)
            sample_size: Optional limit for testing/sampling
            filename: File name if source is a stream
            export_outputs: Whether to write cleaned CSVs and reports to disk
            cleaned_output_path: Custom output path for cleaned CSV
            basket_output_path: Custom output path for basket CSV
            
        Returns:
            Dictionary containing before/after metrics, cleaning steps, outlier stats,
            validation results, and OLAP readiness.
        """
        # -------------------------------------------------------------------
        # STEP 0: Load Raw Data & Inspect File Safely
        # -------------------------------------------------------------------
        df_raw, file_metadata = DatasetLoader.load_data(
            source=source,
            sheet_name=sheet_name,
            sample_size=sample_size,
            filename=filename,
        )

        initial_row_count = int(len(df_raw))

        # -------------------------------------------------------------------
        # STEP 1: Pre-flight Suitability Check (Can it be analyzed & cleaned?)
        # -------------------------------------------------------------------
        schema_info = self.schema_detector.detect_schema(list(df_raw.columns))
        mapped = schema_info["mapped_columns"]

        # Check required fields
        essential_fields = ["invoice_no", "stock_code", "quantity", "unit_price", "invoice_date"]
        missing_essentials = [f for f in essential_fields if f not in mapped]

        if missing_essentials:
            return {
                "can_be_analyzed": False,
                "status": "REJECTED_UNSUITABLE",
                "message": f"Dataset cannot be analyzed: missing critical transaction fields: {missing_essentials}.",
                "schema_mapping": schema_info,
                "file_metadata": file_metadata,
                "cleaning_summary": [],
                "olap_ready": False,
            }

        has_source_customer_id = "customer_id" in mapped
        has_source_country = "country" in mapped

        # Standardize column names to canonical uppercase PascalCase for internal pipeline
        reverse_rename = {mapped[field]: self._get_pascal_name(field) for field in mapped if field in mapped}
        df = df_raw.rename(columns=reverse_rename).copy()

        # Fill any optional column that might be missing (e.g., CustomerID or Description or Country)
        for col in REQUIRED_COLUMNS:
            if col not in df.columns:
                if col == "CustomerID":
                    df[col] = "GUEST" if not has_source_customer_id else None
                elif col == "Country":
                    df[col] = "Unknown"
                elif col == "Description":
                    df[col] = "Unknown Item"
                else:
                    df[col] = None

        # Pre-cleaning Raw Quality Assessment
        raw_quality_report = self._assess_raw_quality(df)

        # -------------------------------------------------------------------
        # STEP 2: Initialize Cleaning Summary
        # -------------------------------------------------------------------
        summary = [{
            "Operation": "Original Dataset",
            "Group": "Original Dataset",
            "Rows Before": initial_row_count,
            "Rows Removed": 0,
            "Rows After": initial_row_count,
            "Note": "",
        }]

        # -------------------------------------------------------------------
        # STEP 3: Strip Whitespace from Text Columns
        # -------------------------------------------------------------------
        for col in TEXT_COLUMNS:
            df[col] = df[col].astype("string").str.strip()
        for col in ["InvoiceNo", "StockCode", "CustomerID", "Country"]:
            df[col] = df[col].replace("", pd.NA)

        # -------------------------------------------------------------------
        # STEP 4: Remove Missing Values (CustomerID, Description, Identifiers)
        # -------------------------------------------------------------------
        group_mv = "Missing Value Handling"

        # Rule 4.1: Missing CustomerID
        if has_source_customer_id:
            before = len(df)
            df = df[df["CustomerID"].notna()]
            self._record(summary, "Missing CustomerID", group_mv, before, len(df),
                         "Customer-level analysis needs a real customer")
        else:
            self._record(summary, "Missing CustomerID (No customer tracking in source)", group_mv, len(df), len(df),
                         "Assigned GUEST identifier; dataset suitable for transaction, product, and OLAP analytics")

        # Rule 4.2: Missing Description
        before = len(df)
        df = df[df["Description"].notna()]
        self._record(summary, "Missing Description", group_mv, before, len(df))

        # Rule 4.3: Missing InvoiceNo / StockCode
        before = len(df)
        df = df[df["InvoiceNo"].notna() & df["StockCode"].notna()]
        self._record(summary, "Missing InvoiceNo / StockCode", group_mv, before, len(df),
                     "Essential identifiers for basket analysis")

        # Rule 4.4: Whitespace-only Description
        before = len(df)
        df = df[df["Description"] != ""]
        self._record(summary, "Whitespace-only Description", group_mv, before, len(df))

        # -------------------------------------------------------------------
        # STEP 5: Remove Cancellations (InvoiceNo starts with 'C')
        # -------------------------------------------------------------------
        before = len(df)
        is_cancelled = df["InvoiceNo"].astype(str).str.strip().str.upper().str.startswith("C")
        df = df[~is_cancelled]
        self._record(summary, "Cancelled transactions (InvoiceNo starts with C)",
                     "Cancellation Removal", before, len(df))

        # -------------------------------------------------------------------
        # STEP 6: Remove Non-Positive Quantity (Quantity <= 0)
        # -------------------------------------------------------------------
        before = len(df)
        qty_numeric = pd.to_numeric(df["Quantity"], errors="coerce")
        is_invalid_qty = qty_numeric.isna() | (qty_numeric <= 0)
        df = df[~is_invalid_qty]
        self._record(summary, "Quantity <= 0", "Invalid Quantity Removal", before, len(df))

        # -------------------------------------------------------------------
        # STEP 7: Remove Non-Positive Unit Price (UnitPrice <= 0)
        # -------------------------------------------------------------------
        before = len(df)
        price_numeric = pd.to_numeric(df["UnitPrice"], errors="coerce")
        is_invalid_price = price_numeric.isna() | (price_numeric <= 0)
        df = df[~is_invalid_price]
        self._record(summary, "UnitPrice <= 0", "Invalid Price Removal", before, len(df),
                     "Includes free items, price corrections and bad-debt adjustments")

        # -------------------------------------------------------------------
        # STEP 8: Remove Exact Duplicate Records
        # -------------------------------------------------------------------
        before = len(df)
        compare_cols = [c for c in REQUIRED_COLUMNS if c in df.columns]
        df = df.drop_duplicates(subset=compare_cols, keep="first")
        self._record(summary, "Exact duplicate rows", "Duplicate Removal", before, len(df))

        # -------------------------------------------------------------------
        # STEP 9: Parse & Validate Invoice Dates (Drop unparseable dates)
        # -------------------------------------------------------------------
        before = len(df)
        df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"], errors="coerce")
        df = df[df["InvoiceDate"].notna()]
        self._record(summary, "Invalid InvoiceDate", "Invalid Date Removal", before, len(df))

        # Final Cleaning Summary Row
        summary.append({
            "Operation": "Final Cleaned Dataset",
            "Group": "Final Cleaned Dataset",
            "Rows Before": len(df),
            "Rows Removed": 0,
            "Rows After": len(df),
            "Note": "",
        })

        summary_df = pd.DataFrame(summary)
        rollup_df = self._rollup_summary(summary_df)

        # -------------------------------------------------------------------
        # STEP 10: Type Conversion & Identifier Normalization
        # -------------------------------------------------------------------
        df["InvoiceNo"] = df["InvoiceNo"].astype("string")
        df["StockCode"] = df["StockCode"].astype("string")
        df["Description"] = df["Description"].astype("string")
        df["CustomerID"] = (
            df["CustomerID"]
            .astype("string")
            .str.strip()
            .str.replace(r"\.0+$", "", regex=True)
        )
        df["Country"] = df["Country"].astype("string")
        if "Category" in df.columns:
            df["Category"] = df["Category"].astype("string").str.strip()
        if "City" in df.columns:
            df["City"] = df["City"].astype("string").str.strip()

        qty_num = pd.to_numeric(df["Quantity"], errors="raise")
        df["Quantity"] = qty_num.astype("int64")
        df["UnitPrice"] = pd.to_numeric(df["UnitPrice"], errors="raise").astype("float64")
        df["InvoiceDate"] = pd.to_datetime(df["InvoiceDate"], errors="raise")

        # -------------------------------------------------------------------
        # STEP 11: Feature Engineering
        # -------------------------------------------------------------------
        # TotalRevenue = Quantity * UnitPrice rounded to 4 decimals
        df["TotalRevenue"] = (df["Quantity"] * df["UnitPrice"]).round(4)

        # Calendar and temporal dimensions for OLAP roll-up and drill-down
        date_series = df["InvoiceDate"]
        df["Year"] = date_series.dt.year.astype("int64")
        df["Month"] = date_series.dt.month.astype("int64")
        df["MonthName"] = date_series.dt.month_name().astype("string")
        df["Quarter"] = date_series.dt.quarter.astype("int64")
        df["Day"] = date_series.dt.day.astype("int64")
        df["DayOfWeek"] = date_series.dt.day_name().astype("string")
        df["Hour"] = date_series.dt.hour.astype("int64")
        df["YearMonth"] = date_series.dt.strftime("%Y-%m").astype("string")

        # -------------------------------------------------------------------
        # STEP 12: Statistical Outlier Analysis (IQR Method, No Deletion)
        # -------------------------------------------------------------------
        outlier_summary = self._calculate_iqr_outliers(df)

        # -------------------------------------------------------------------
        # STEP 13: Prepare Market Basket Input (Invoice-Product Pairs)
        # -------------------------------------------------------------------
        basket_df, basket_stats = self._prepare_basket_input(df)

        # -------------------------------------------------------------------
        # STEP 14: Final Data Quality Validation
        # -------------------------------------------------------------------
        validation_results = self._validate_cleaned_data(df)

        # -------------------------------------------------------------------
        # STEP 15: Export Artifacts (Cleaned CSV, Basket CSV, Reports)
        # -------------------------------------------------------------------
        file_stem = Path(file_metadata.get("filename") or "retail").stem.lower().replace(" ", "_")
        if cleaned_output_path:
            cleaned_path = Path(cleaned_output_path)
        elif "online_retail" in file_stem:
            cleaned_path = settings.CLEANED_DATA_FILE
        else:
            cleaned_path = settings.DATA_PROCESSED_DIR / f"{file_stem}_cleaned.csv"

        if basket_output_path:
            basket_path = Path(basket_output_path)
        elif "online_retail" in file_stem:
            basket_path = settings.BASKET_DATA_FILE
        else:
            basket_path = settings.DATA_PROCESSED_DIR / f"{file_stem}_basket.csv"

        # Map to canonical snake_case schema for export
        renamed_df = df.rename(columns=SNAKE_CASE_MAP)
        export_cols = [c for c in EXPORT_COLUMNS if c in renamed_df.columns]
        for extra in ["category", "city"]:
            if extra in renamed_df.columns and extra not in export_cols:
                export_cols.append(extra)
        cleaned_export_df = renamed_df[export_cols].copy()

        if export_outputs:
            cleaned_path.parent.mkdir(parents=True, exist_ok=True)
            basket_path.parent.mkdir(parents=True, exist_ok=True)
            settings.PREPROCESSING_DIR.mkdir(parents=True, exist_ok=True)

            # Export cleaned CSV
            cleaned_export_df.to_csv(cleaned_path, index=False, encoding="utf-8")
            # Export basket input CSV
            basket_df.to_csv(basket_path, index=False, encoding="utf-8")
            # Export cleaning summary
            summary_df.to_csv(settings.PREPROCESSING_DIR / "cleaning_summary.csv", index=False)
            rollup_df.to_csv(settings.PREPROCESSING_DIR / "cleaning_summary_rollup.csv", index=False)
            raw_quality_report.to_csv(settings.PREPROCESSING_DIR / "data_quality_report.csv", index=False)

        # -------------------------------------------------------------------
        # Return Execution Report & OLAP Readiness Status
        # -------------------------------------------------------------------
        cleaned_row_count = int(len(df))
        removed_count = initial_row_count - cleaned_row_count
        retention_pct = round((cleaned_row_count / initial_row_count) * 100, 4) if initial_row_count > 0 else 0.0

        return {
            "can_be_analyzed": True,
            "status": "SUCCESSFULLY_CLEANED",
            "olap_ready": True,
            "initial_rows": initial_row_count,
            "cleaned_rows": cleaned_row_count,
            "removed_rows": removed_count,
            "retention_percentage": retention_pct,
            "unique_invoices": int(df["InvoiceNo"].nunique()),
            "unique_customers": int(df["CustomerID"].nunique()),
            "unique_products": int(df["StockCode"].nunique()),
            "total_revenue": round(float(df["TotalRevenue"].sum()), 2),
            "date_range": {
                "min": str(df["InvoiceDate"].min()),
                "max": str(df["InvoiceDate"].max()),
                "span_days": int((df["InvoiceDate"].max() - df["InvoiceDate"].min()).total_seconds() / 86400),
            },
            "cleaning_summary": summary_df.to_dict(orient="records"),
            "rollup_summary": rollup_df.to_dict(orient="records"),
            "outlier_analysis": outlier_summary,
            "basket_statistics": basket_stats,
            "validation_checks": validation_results.to_dict(orient="records"),
            "file_paths": {
                "cleaned_csv": str(cleaned_path),
                "basket_csv": str(basket_path),
                "cleaning_summary_csv": str(settings.PREPROCESSING_DIR / "cleaning_summary.csv"),
                "quality_report_csv": str(settings.PREPROCESSING_DIR / "data_quality_report.csv"),
            },
        }

    # -----------------------------------------------------------------------
    # Helper Methods
    # -----------------------------------------------------------------------

    def _get_pascal_name(self, canonical_snake: str) -> str:
        mapping = {
            "invoice_no": "InvoiceNo",
            "stock_code": "StockCode",
            "description": "Description",
            "quantity": "Quantity",
            "invoice_date": "InvoiceDate",
            "unit_price": "UnitPrice",
            "customer_id": "CustomerID",
            "country": "Country",
            "category": "Category",
            "city": "City",
        }
        return mapping.get(canonical_snake, canonical_snake)

    def _record(self, summary: List[Dict], op: str, group: str, before: int, after: int, note: str = ""):
        summary.append({
            "Operation": op,
            "Group": group,
            "Rows Before": before,
            "Rows Removed": before - after,
            "Rows After": after,
            "Note": note,
        })

    def _assess_raw_quality(self, df: pd.DataFrame) -> pd.DataFrame:
        total = len(df)
        rows = []

        def add(category, metric, value, pct=None):
            rows.append({
                "Category": category,
                "Metric": metric,
                "Value": int(value),
                "Percentage": None if pct is None else round(float(pct), 4),
            })

        add("Shape", "Total rows", total)
        add("Shape", "Total columns", len(df.columns))

        for col in REQUIRED_COLUMNS:
            if col in df.columns:
                n_miss = int(df[col].isna().sum())
                add("Missing values", f"Missing in {col}", n_miss, (100 * n_miss / total) if total else 0)

        compare_cols = [c for c in df.columns if c in REQUIRED_COLUMNS]
        add("Duplicates", "Completely duplicated rows", int(df.duplicated(subset=compare_cols).sum()))

        inv_text = df["InvoiceNo"].astype("string").str.strip().str.upper()
        n_cancelled = int(inv_text.str.startswith("C").fillna(False).sum())
        add("Rule violations", "Cancelled transactions (InvoiceNo starts with C)", n_cancelled,
            (100 * n_cancelled / total) if total else 0)

        qty_num = pd.to_numeric(df["Quantity"], errors="coerce")
        price_num = pd.to_numeric(df["UnitPrice"], errors="coerce")
        add("Rule violations", "Quantity <= 0 (or not numeric)", int((qty_num.isna() | (qty_num <= 0)).sum()))
        add("Rule violations", "UnitPrice <= 0 (or not numeric)", int((price_num.isna() | (price_num <= 0)).sum()))

        if "Description" in df.columns:
            n_blank = int(df["Description"].astype("string").str.strip().eq("").sum())
            add("Rule violations", "Whitespace-only descriptions", n_blank)

        parsed_date = pd.to_datetime(df["InvoiceDate"], errors="coerce")
        n_inv_dates = int((parsed_date.isna() & df["InvoiceDate"].notna()).sum())
        add("Rule violations", "Invalid invoice dates", n_inv_dates)

        return pd.DataFrame(rows)

    def _rollup_summary(self, detailed: pd.DataFrame) -> pd.DataFrame:
        order = [
            "Original Dataset", "Missing Value Handling", "Cancellation Removal",
            "Invalid Quantity Removal", "Invalid Price Removal", "Duplicate Removal",
            "Invalid Date Removal", "Final Cleaned Dataset"
        ]
        rows = []
        for grp in order:
            part = detailed[detailed["Group"] == grp]
            if not part.empty:
                rows.append({
                    "Operation": grp,
                    "Rows Before": int(part["Rows Before"].iloc[0]),
                    "Rows Removed": int(part["Rows Removed"].sum()),
                    "Rows After": int(part["Rows After"].iloc[-1]),
                })
        return pd.DataFrame(rows)

    def _calculate_iqr_outliers(self, df: pd.DataFrame) -> Dict[str, Any]:
        results = {}
        for col in ["Quantity", "UnitPrice", "TotalRevenue"]:
            series = df[col]
            q1 = float(series.quantile(0.25))
            q3 = float(series.quantile(0.75))
            iqr = q3 - q1
            lower = float(q1 - 1.5 * iqr)
            upper = float(q3 + 1.5 * iqr)
            outliers_mask = (series < lower) | (series > upper)
            n_outliers = int(outliers_mask.sum())
            pct = round(float((n_outliers / len(series)) * 100), 4) if len(series) > 0 else 0.0

            results[col] = {
                "mean": round(float(series.mean()), 4),
                "std": round(float(series.std()), 4),
                "min": float(series.min()),
                "q1": round(q1, 4),
                "median": round(float(series.median()), 4),
                "q3": round(q3, 4),
                "max": float(series.max()),
                "iqr": round(iqr, 4),
                "lower_fence": round(lower, 4),
                "upper_fence": round(upper, 4),
                "outlier_count": n_outliers,
                "outlier_percentage": pct,
                "action_taken": "Retained authentic wholesale/extreme transactions without deletion.",
            }
        return results

    def _prepare_basket_input(self, df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        upper_stock = df["StockCode"].astype("string").str.upper()
        is_service = upper_stock.isin(NON_PRODUCT_CODES) | upper_stock.str.startswith(NON_PRODUCT_PREFIXES)

        data = df.loc[~is_service, ["InvoiceNo", "StockCode", "Quantity"]].copy()
        pairs = data.groupby(["InvoiceNo", "StockCode"], as_index=False)["Quantity"].sum()
        pairs = pairs[pairs["Quantity"] > 0]

        items_per_inv = pairs.groupby("InvoiceNo")["StockCode"].transform("size")
        pairs = pairs[items_per_inv >= 2]

        basket = pairs[["InvoiceNo", "StockCode"]].rename(
            columns={"InvoiceNo": "invoice_no", "StockCode": "stock_code"}
        ).reset_index(drop=True)

        stats = {
            "invoices_before": int(df["InvoiceNo"].nunique()),
            "invoices_after": int(basket["invoice_no"].nunique()),
            "distinct_products": int(basket["stock_code"].nunique()),
            "distinct_pairs": int(len(basket)),
            "service_records_excluded": int(is_service.sum()),
        }
        return basket, stats

    def _validate_cleaned_data(self, df: pd.DataFrame) -> pd.DataFrame:
        checks = []

        def check(name, passed, detail=""):
            checks.append({"Check": name, "Passed": bool(passed), "Detail": detail})

        check("Dataset has at least one record", len(df) >= 1, f"{len(df):,} rows")
        check("No missing CustomerID", df["CustomerID"].isna().sum() == 0)
        check("No missing InvoiceNo / StockCode",
              df["InvoiceNo"].isna().sum() == 0 and df["StockCode"].isna().sum() == 0)
        check("No missing Description", df["Description"].isna().sum() == 0)
        check("No cancelled transactions",
              not df["InvoiceNo"].astype(str).str.upper().str.startswith("C").any())
        check("No Quantity <= 0", (df["Quantity"] > 0).all())
        check("No UnitPrice <= 0", (df["UnitPrice"] > 0).all())
        check("No exact duplicate rows", df.duplicated().sum() == 0,
              f"{int(df.duplicated().sum())} duplicates")
        check("No invalid / missing InvoiceDate", df["InvoiceDate"].notna().all())
        check("InvoiceDate is datetime", pd.api.types.is_datetime64_any_dtype(df["InvoiceDate"]))
        check("No missing TotalRevenue", df["TotalRevenue"].notna().all())
        expected_rev = df["Quantity"] * df["UnitPrice"]
        check("TotalRevenue == Quantity x UnitPrice",
              np.allclose(df["TotalRevenue"], expected_rev, atol=1e-4))
        check("CustomerID has no '.0' suffix",
              not df["CustomerID"].astype(str).str.contains(r"\.0$", regex=True).any())

        res_df = pd.DataFrame(checks)
        failed = res_df[~res_df["Passed"]]
        if len(failed) > 0:
            raise ValueError(f"Cleaned dataset validation failed on checks:\n{failed.to_string(index=False)}")

        return res_df
