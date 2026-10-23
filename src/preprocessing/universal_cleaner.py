"""
Universal Data Cleaning Engine.
Generates dynamic cleaning plans tailored to arbitrary uploaded datasets.
Applies configurable missing-value strategies, type standardizations, duplicate handling,
and non-destructive outlier detection without forcing non-retail data into fixed retail rules.
"""

from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union, Any, BinaryIO
import re
import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from src.profiling.column_role_detector import ColumnRoleDetector, ROLE_TRANSACTION_ID, ROLE_PRODUCT_ID, ROLE_CUSTOMER_ID, ROLE_TIMESTAMP, ROLE_MONETARY, ROLE_QUANTITY
from src.profiling.schema_detector import SchemaDetector


class CleaningConfig(BaseModel):
    """User-configurable parameters for universal data cleaning."""
    domain_override: Optional[str] = Field(default=None, description="Force domain: 'retail_transaction' or 'generic_tabular' or None for auto-detect")
    remove_exact_duplicates: bool = Field(default=True, description="Remove exact identical rows")
    normalize_headers: bool = Field(default=True, description="Normalize column headers to clean snake_case")
    impute_numeric_strategy: str = Field(default="keep", description="Default strategy for missing numeric values: 'keep', 'median', 'mean', 'drop'")
    impute_categorical_strategy: str = Field(default="fill_unknown", description="Default strategy for missing categorical values: 'fill_unknown', 'keep', 'drop'")
    column_specific_strategies: Dict[str, str] = Field(default_factory=dict, description="Override strategy per specific column name")
    
    # Retail-specific rules (only activated if domain is retail_transaction)
    apply_retail_domain_rules: bool = Field(default=True, description="Apply retail cancellation/non-positive filtering only if retail domain detected")
    drop_retail_cancellations: bool = Field(default=True, description="Remove invoices starting with 'C' in retail mode")
    drop_retail_negative_quantity: bool = Field(default=True, description="Remove quantity <= 0 in retail mode")
    drop_retail_negative_price: bool = Field(default=True, description="Remove unit_price <= 0 in retail mode")
    drop_retail_missing_customer: bool = Field(default=True, description="Drop null customer IDs only if customer column was present in raw data")


class UniversalCleaner:
    """Executes dataset-tailored, transparent data cleaning plans."""

    def __init__(self):
        self.schema_detector = SchemaDetector()

    def detect_domain(self, df: pd.DataFrame) -> Tuple[str, Dict[str, Any]]:
        """
        Detects whether the uploaded file represents a retail transaction log,
        time-series tabular data, or generic tabular data.
        """
        roles = ColumnRoleDetector.infer_column_roles(df)
        schema = self.schema_detector.detect_schema(list(df.columns))
        mapped = schema["mapped_columns"]

        has_trans_id = "invoice_no" in mapped or any(r["suggested_role"] == ROLE_TRANSACTION_ID for r in roles.values())
        has_item_id = "stock_code" in mapped or any(r["suggested_role"] == ROLE_PRODUCT_ID for r in roles.values())
        has_qty = "quantity" in mapped or any(r["suggested_role"] == ROLE_QUANTITY for r in roles.values())
        has_price = "unit_price" in mapped or any(r["suggested_role"] == ROLE_MONETARY for r in roles.values())
        has_date = "invoice_date" in mapped or any(r["suggested_role"] == ROLE_TIMESTAMP for r in roles.values())

        if has_trans_id and has_item_id and (has_qty or has_price):
            domain = "retail_transaction"
        elif has_date:
            domain = "time_series_tabular"
        else:
            domain = "generic_tabular"

        return domain, {
            "inferred_roles": roles,
            "schema_mapping": schema,
            "has_transaction_id": has_trans_id,
            "has_item_id": has_item_id,
            "has_quantity": has_qty,
            "has_price": has_price,
            "has_date": has_date,
        }

    def generate_cleaning_plan(self, df: pd.DataFrame, config: Optional[CleaningConfig] = None) -> Dict[str, Any]:
        """
        Generates a transparent, reviewable cleaning plan without altering data.
        """
        cfg = config or CleaningConfig()
        domain, meta = self.detect_domain(df)
        if cfg.domain_override:
            domain = cfg.domain_override

        proposed_steps = []

        # 1. Header normalization
        if cfg.normalize_headers:
            proposed_steps.append({
                "step_number": 1,
                "operation": "Column Header Normalization",
                "description": "Strip leading/trailing whitespace, replace spaces/punctuations with clean snake_case.",
                "action": "Transform column names",
            })

        # 2. Duplicate detection
        dup_count = int(df.duplicated().sum())
        proposed_steps.append({
            "step_number": 2,
            "operation": "Exact Duplicate Removal",
            "description": f"Found {dup_count:,} exact duplicate rows. " + ("Will remove exact duplicates." if cfg.remove_exact_duplicates else "Preserving duplicates per user config."),
            "action": "Drop exact duplicates" if cfg.remove_exact_duplicates else "Keep",
            "detected_count": dup_count,
        })

        # 3. Missing value strategies
        missing_summary = {}
        for col in df.columns:
            n_miss = int(df[col].isna().sum())
            if n_miss > 0:
                pct = round(float((n_miss / len(df)) * 100), 2)
                strat = cfg.column_specific_strategies.get(col)
                if not strat:
                    strat = cfg.impute_numeric_strategy if pd.api.types.is_numeric_dtype(df[col]) else cfg.impute_categorical_strategy
                missing_summary[col] = {"missing_count": n_miss, "missing_pct": pct, "recommended_strategy": strat}

        proposed_steps.append({
            "step_number": 3,
            "operation": "Missing Value Handling",
            "description": f"{len(missing_summary)} columns have missing values.",
            "details": missing_summary,
        })

        # 4. Domain specific rules
        if domain == "retail_transaction" and cfg.apply_retail_domain_rules:
            proposed_steps.append({
                "step_number": 4,
                "operation": "Retail Domain Business Logic",
                "description": "Filter cancellation invoices (prefix 'C') and non-positive prices/quantities to isolate net revenue.",
                "rules": {
                    "drop_cancellations": cfg.drop_retail_cancellations,
                    "drop_negative_quantity": cfg.drop_retail_negative_quantity,
                    "drop_negative_price": cfg.drop_retail_negative_price,
                }
            })
        else:
            proposed_steps.append({
                "step_number": 4,
                "operation": "Generic Domain Protection",
                "description": "Negative numbers and zero values are recognized as legitimate observations (e.g. temperatures, differences, margins) and preserved.",
            })

        # 5. Outlier detection
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
        proposed_steps.append({
            "step_number": 5,
            "operation": "Outlier Detection (Non-Destructive)",
            "description": f"Calculate IQR fences on {len(num_cols)} numeric columns. Extreme values logged but preserved without deletion.",
        })

        return {
            "dataset_domain": domain,
            "total_rows": len(df),
            "total_columns": df.shape[1],
            "proposed_steps": proposed_steps,
            "configurable_options": cfg.model_dump(),
        }

    def clean_dataset(
        self,
        df_raw: pd.DataFrame,
        config: Optional[CleaningConfig] = None,
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Executes dataset-tailored cleaning with full transformation audit log.
        """
        cfg = config or CleaningConfig()
        domain, domain_meta = self.detect_domain(df_raw)
        if cfg.domain_override:
            domain = cfg.domain_override

        df = df_raw.copy()
        initial_rows = len(df)
        initial_cols = df.shape[1]
        initial_nulls = int(df.isna().sum().sum())
        initial_dups = int(df.duplicated().sum())

        log = []

        def record(op: str, before: int, after: int, note: str = ""):
            log.append({
                "operation": op,
                "rows_before": before,
                "rows_removed": before - after,
                "rows_after": after,
                "note": note,
            })

        record("Raw Ingestion", initial_rows, initial_rows, f"Detected domain: {domain}")

        # STEP 1: Normalize column headers
        if cfg.normalize_headers:
            renamed = {}
            for col in df.columns:
                clean_name = re.sub(r"[^\w\s]", "", str(col)).strip()
                clean_name = re.sub(r"\s+", "_", clean_name).lower()
                renamed[col] = clean_name if clean_name else f"col_{len(renamed)}"
            df = df.rename(columns=renamed)
            record("Column Header Normalization", len(df), len(df), f"Normalized {len(renamed)} column headers to clean snake_case")

        # STEP 2: Drop completely empty rows or columns
        before = len(df)
        df = df.dropna(how="all")
        record("Empty Row Removal", before, len(df), "Dropped rows where all columns were NaN")
        df = df.dropna(axis=1, how="all")

        # STEP 3: Strip whitespace from string columns
        for col in df.columns:
            if df[col].dtype == "object" or isinstance(df[col].dtype, pd.StringDtype):
                df[col] = df[col].astype("string").str.strip()
                df[col] = df[col].replace("", pd.NA)

        # STEP 4: Exact duplicate removal
        if cfg.remove_exact_duplicates:
            before = len(df)
            df = df.drop_duplicates(keep="first")
            record("Exact Duplicate Removal", before, len(df), f"Removed {before - len(df)} duplicate records")

        # STEP 5: Retail-specific rules (ONLY if retail domain and enabled)
        if domain == "retail_transaction" and cfg.apply_retail_domain_rules:
            # Map canonical names in normalized columns
            schema = self.schema_detector.detect_schema(list(df.columns))
            mapped = schema["mapped_columns"]

            # Cancellations
            if cfg.drop_retail_cancellations and "invoice_no" in mapped:
                inv_col = mapped["invoice_no"]
                before = len(df)
                is_cancelled = df[inv_col].astype(str).str.upper().str.startswith("C")
                df = df[~is_cancelled]
                record("Retail Cancellation Removal", before, len(df), f"Removed transactions where {inv_col} starts with 'C'")

            # Negative quantities
            if cfg.drop_retail_negative_quantity and "quantity" in mapped:
                qty_col = mapped["quantity"]
                before = len(df)
                qty_num = pd.to_numeric(df[qty_col], errors="coerce")
                df = df[qty_num.notna() & (qty_num > 0)]
                record("Retail Invalid Quantity Removal", before, len(df), f"Removed non-positive {qty_col} <= 0")

            # Negative or zero unit prices
            if cfg.drop_retail_negative_price and "unit_price" in mapped:
                price_col = mapped["unit_price"]
                before = len(df)
                price_num = pd.to_numeric(df[price_col], errors="coerce")
                df = df[price_num.notna() & (price_num > 0)]
                record("Retail Invalid Price Removal", before, len(df), f"Removed non-positive {price_col} <= 0")

            # Missing customer ID handling
            if "customer_id" in mapped and cfg.drop_retail_missing_customer:
                cust_col = mapped["customer_id"]
                before = len(df)
                df = df[df[cust_col].notna()]
                record("Retail Missing Customer Removal", before, len(df), f"Removed records missing {cust_col}")
            elif "customer_id" not in mapped:
                df["customer_id"] = "GUEST"
                record("POS Guest Customer Assignment", len(df), len(df), "Source dataset lacks customer IDs; assigned 'GUEST'")

        # STEP 6: Generic missing value handling
        for col in df.columns:
            if df[col].isna().sum() == 0:
                continue

            strat = cfg.column_specific_strategies.get(col)
            if not strat:
                strat = cfg.impute_numeric_strategy if pd.api.types.is_numeric_dtype(df[col]) else cfg.impute_categorical_strategy

            before = len(df)
            if strat == "drop":
                df = df[df[col].notna()]
                record(f"Missing Value Drop: {col}", before, len(df), f"Dropped rows with missing {col}")
            elif strat == "median" and pd.api.types.is_numeric_dtype(df[col]):
                med = df[col].median()
                df[col] = df[col].fillna(med)
                record(f"Missing Value Imputation: {col}", before, len(df), f"Imputed with median {med}")
            elif strat == "mean" and pd.api.types.is_numeric_dtype(df[col]):
                mn = round(float(df[col].mean()), 4)
                df[col] = df[col].fillna(mn)
                record(f"Missing Value Imputation: {col}", before, len(df), f"Imputed with mean {mn}")
            elif strat == "fill_unknown" and not pd.api.types.is_numeric_dtype(df[col]):
                df[col] = df[col].fillna("UNKNOWN")
                record(f"Missing Value Fill: {col}", before, len(df), "Filled with 'UNKNOWN'")

        # STEP 7: Parse datetime columns & add temporal dimensions if applicable
        date_cols = [c for c in df.columns if any(k in c.lower() for k in ["date", "time", "timestamp"])]
        for c in date_cols:
            parsed = pd.to_datetime(df[c], errors="coerce")
            if parsed.notna().mean() >= 0.7:
                df[c] = parsed
                # If retail or time-series, add calendar features
                if "year" not in df.columns:
                    df["year"] = parsed.dt.year
                if "month" not in df.columns:
                    df["month"] = parsed.dt.month
                if "quarter" not in df.columns:
                    df["quarter"] = parsed.dt.quarter

        # STEP 8: Statistical Outlier Analysis (IQR Method, No Deletion)
        outlier_stats = {}
        for col in df.columns:
            if pd.api.types.is_numeric_dtype(df[col]):
                series = df[col].dropna()
                if len(series) >= 4:
                    q1 = float(series.quantile(0.25))
                    q3 = float(series.quantile(0.75))
                    iqr = q3 - q1
                    lower = float(q1 - 1.5 * iqr)
                    upper = float(q3 + 1.5 * iqr)
                    mask = (series < lower) | (series > upper)
                    n_outliers = int(mask.sum())
                    pct = round(float((n_outliers / len(series)) * 100), 2)
                    outlier_stats[col] = {
                        "q1": round(q1, 4),
                        "median": round(float(series.median()), 4),
                        "q3": round(q3, 4),
                        "iqr": round(iqr, 4),
                        "lower_fence": round(lower, 4),
                        "upper_fence": round(upper, 4),
                        "outlier_count": n_outliers,
                        "outlier_percentage": pct,
                        "action": "Authentic extreme observations retained without deletion.",
                    }

        final_rows = len(df)
        final_cols = df.shape[1]
        final_nulls = int(df.isna().sum().sum())
        final_dups = int(df.duplicated().sum())
        retention_pct = round(float((final_rows / max(initial_rows, 1)) * 100), 2)

        summary_metrics = {
            "initial_rows": initial_rows,
            "cleaned_rows": final_rows,
            "rows_removed": initial_rows - final_rows,
            "retention_rate_pct": retention_pct,
            "initial_columns": initial_cols,
            "cleaned_columns": final_cols,
            "initial_missing_cells": initial_nulls,
            "cleaned_missing_cells": final_nulls,
            "initial_duplicates": initial_dups,
            "cleaned_duplicates": final_dups,
            "dataset_domain": domain,
        }

        report = {
            "summary_metrics": summary_metrics,
            "transformation_log": log,
            "outlier_analysis": outlier_stats,
            "columns": list(df.columns),
            "sample_records": df.head(5).to_dict(orient="records"),
        }

        return df, report
