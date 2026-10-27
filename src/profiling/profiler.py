"""
Dataset Profiler Orchestrator for Retail Analytics.
Performs non-destructive dataset profiling, calculates quality metrics,
executes suitability assessments, and outputs structured JSON and Markdown reports.
"""

from pathlib import Path
from typing import Dict, List, Optional, Union, Any, BinaryIO
import json
import datetime
import pandas as pd
import numpy as np

from src.config import settings
from src.profiling.data_loader import DatasetLoader
from src.profiling.schema_detector import SchemaDetector
from src.profiling.suitability_evaluator import SuitabilityEvaluator
from src.profiling.column_role_detector import ColumnRoleDetector

# Common non-product codes in retail datasets
NON_PRODUCT_CODES = {
    "POST", "DOT", "M", "D", "S", "B", "C2", "BANK CHARGES", "ADJUST",
    "ADJUST2", "AMAZONFEE", "CRUK", "TEST001", "TEST002", "MANUAL", "POSTAGE"
}


def safe_json_serialize(obj: Any) -> Any:
    """Recursively convert numpy and pandas types to standard Python primitives for JSON."""
    if isinstance(obj, (np.integer, np.int64, np.int32)):
        return int(obj)
    elif isinstance(obj, (float, np.floating)):
        # NaN/inf are not valid JSON; FastAPI refuses to encode them.
        return float(obj) if np.isfinite(obj) else None
    elif isinstance(obj, np.ndarray):
        return [safe_json_serialize(i) for i in obj.tolist()]
    elif isinstance(obj, (pd.Timestamp, datetime.datetime, datetime.date)):
        return obj.isoformat()
    elif isinstance(obj, dict):
        return {k: safe_json_serialize(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [safe_json_serialize(i) for i in obj]
    return obj


class DatasetProfiler:
    """Profiles retail transaction datasets and evaluates analytical suitability."""

    def __init__(self):
        self.schema_detector = SchemaDetector()

    def profile_dataset(
        self,
        source: Union[str, Path, BinaryIO],
        sheet_name: Optional[Union[str, int, List[Union[str, int]]]] = None,
        sample_size: Optional[int] = None,
        filename: Optional[str] = None,
        save_report: bool = True,
    ) -> Dict[str, Any]:
        """
        Profiles a dataset file or buffer.
        
        Args:
            source: File path or stream
            sheet_name: Specific sheet name if Excel
            sample_size: Row limit for fast evaluation
            filename: Name of file if source is a stream
            save_report: Whether to persist JSON and Markdown reports to disk
            
        Returns:
            Dictionary containing complete profiling report.
        """
        # 1. Load data safely without modifying original file
        df, file_metadata = DatasetLoader.load_data(
            source=source,
            sheet_name=sheet_name,
            sample_size=sample_size,
            filename=filename,
        )

        # 2. Detect schema
        schema_info = self.schema_detector.detect_schema(list(df.columns))
        mapped = schema_info["mapped_columns"]

        # 3. Compute column-level quality metrics
        column_profiles = {}
        for col in df.columns:
            series = df[col]
            missing_count = int(series.isna().sum())
            missing_pct = float((missing_count / len(df)) * 100) if len(df) > 0 else 0.0
            unique_count = int(series.nunique(dropna=True))

            col_profile = {
                "source_column": col,
                "canonical_mapped_field": schema_info["reverse_mapping"].get(col),
                "dtype": str(series.dtype),
                "total_count": int(len(series)),
                "missing_count": missing_count,
                "missing_pct": round(missing_pct, 4),
                "unique_count": unique_count,
                "sample_values": [str(v) for v in series.dropna().head(3).tolist()],
            }

            # Numerical stats if numeric column
            if pd.api.types.is_numeric_dtype(series):
                valid_num = series.dropna()
                if len(valid_num) > 0:
                    q1 = float(valid_num.quantile(0.25))
                    q3 = float(valid_num.quantile(0.75))
                    col_profile["numeric_stats"] = {
                        "min": float(valid_num.min()),
                        "max": float(valid_num.max()),
                        "mean": round(float(valid_num.mean()), 4),
                        "median": round(float(valid_num.median()), 4),
                        "std": round(float(valid_num.std()), 4) if len(valid_num) > 1 else 0.0,
                        "q1": round(q1, 4),
                        "q3": round(q3, 4),
                        "iqr": round(q3 - q1, 4),
                        "non_positive_count": int((valid_num <= 0).sum()),
                    }

            column_profiles[col] = col_profile

        # 4. Compute comprehensive retail transaction metrics
        quality_metrics = self._calculate_retail_metrics(df, mapped)

        # 5. Evaluate suitability for 8 core DMDW tasks and 13 universal capabilities
        suitability_assessments = SuitabilityEvaluator.evaluate_all(
            df=df, mapped_cols=mapped, quality_metrics=quality_metrics
        )
        feasibility_report = SuitabilityEvaluator.evaluate_capability_registry(
            df=df, mapped_cols=mapped, quality_metrics=quality_metrics
        )
        inferred_roles = ColumnRoleDetector.infer_column_roles(df)

        # 6. Extract sample records (first 5)
        sample_records = df.head(5).to_dict(orient="records")
        # Format datetimes in sample records for JSON safety
        sample_records = safe_json_serialize(sample_records)

        data_preview = {
            "row_count": int(len(df)),
            "column_count": int(df.shape[1]),
            "column_names": list(df.columns),
            "inferred_data_types": {c: str(df[c].dtype) for c in df.columns},
            "inferred_roles": inferred_roles,
            "sample_records": sample_records,
        }

        # 7. Generate readable Markdown summary
        readable_summary = self._generate_readable_summary(
            file_metadata=file_metadata,
            schema_info=schema_info,
            quality_metrics=quality_metrics,
            suitability=suitability_assessments,
        )

        # 8. Assemble full report structure
        timestamp = datetime.datetime.now().isoformat()
        full_report = {
            "metadata": {
                "generated_at": timestamp,
                "file_info": file_metadata,
                "profiler_version": "1.0.0",
            },
            "schema_mapping": schema_info,
            "inferred_roles": inferred_roles,
            "column_profiles": column_profiles,
            "quality_metrics": quality_metrics,
            "suitability_assessments": suitability_assessments,
            "feasibility_report": feasibility_report,
            "data_preview": data_preview,
            "sample_records": sample_records,
            "readable_summary": readable_summary,
        }

        full_report = safe_json_serialize(full_report)

        # 9. Optionally persist report
        if save_report:
            self._save_reports(full_report, file_metadata["filename"], readable_summary)

        return full_report

    def _calculate_retail_metrics(
        self, df: pd.DataFrame, mapped: Dict[str, str]
    ) -> Dict[str, Any]:
        """Calculates specific retail data quality checks."""
        metrics: Dict[str, Any] = {
            "total_rows": int(len(df)),
            "total_columns": int(df.shape[1]),
            "exact_duplicate_rows": int(df.duplicated().sum()),
            "exact_duplicate_pct": round(float((df.duplicated().sum() / len(df)) * 100), 4) if len(df) > 0 else 0.0,
        }

        # Customer ID metrics
        if "customer_id" in mapped:
            cust_col = mapped["customer_id"]
            cust_series = df[cust_col]
            missing_cust = int(cust_series.isna().sum())
            metrics["missing_customer_id_count"] = missing_cust
            metrics["missing_customer_id_pct"] = round(float((missing_cust / len(df)) * 100), 4)
            metrics["unique_customers"] = int(cust_series.dropna().nunique())
        else:
            metrics["missing_customer_id_count"] = None
            metrics["missing_customer_id_pct"] = None
            metrics["unique_customers"] = 0

        # Invoice metrics & cancellations
        if "invoice_no" in mapped:
            inv_col = mapped["invoice_no"]
            inv_series = df[inv_col].astype(str)
            metrics["unique_invoices"] = int(df[inv_col].dropna().nunique())
            
            # Cancellation detection: standard starts with 'C'
            cancellations = inv_series.str.startswith("C", na=False)
            metrics["cancellation_rows"] = int(cancellations.sum())
            metrics["cancellation_pct"] = round(float((cancellations.sum() / len(df)) * 100), 4)
            metrics["cancellation_unique_invoices"] = int(df.loc[cancellations, inv_col].nunique())

            # Multi-item basket metrics
            if "stock_code" in mapped:
                stock_col = mapped["stock_code"]
                items_per_inv = df.groupby(inv_col)[stock_col].nunique()
                multi_item = int((items_per_inv >= 2).sum())
                single_item = int((items_per_inv == 1).sum())
                metrics["multi_item_invoices"] = multi_item
                metrics["single_item_invoices"] = single_item
                metrics["multi_item_invoice_pct"] = round(
                    float((multi_item / len(items_per_inv)) * 100), 4
                ) if len(items_per_inv) > 0 else 0.0
                metrics["avg_distinct_items_per_invoice"] = round(float(items_per_inv.mean()), 2) if len(items_per_inv) > 0 else 0.0
        else:
            metrics["unique_invoices"] = 0
            metrics["cancellation_rows"] = 0
            metrics["cancellation_pct"] = 0.0
            metrics["multi_item_invoice_pct"] = 0.0

        # Products & SKUs
        if "stock_code" in mapped:
            stock_col = mapped["stock_code"]
            stock_series = df[stock_col].astype(str).str.strip().str.upper()
            metrics["unique_stock_codes"] = int(df[stock_col].dropna().nunique())
            
            # Check non-product service SKUs
            service_mask = stock_series.isin(NON_PRODUCT_CODES) | stock_series.str.startswith("GIFT_")
            metrics["service_code_rows"] = int(service_mask.sum())
            metrics["service_code_pct"] = round(float((service_mask.sum() / len(df)) * 100), 4)
        else:
            metrics["unique_stock_codes"] = 0
            metrics["service_code_rows"] = 0
            metrics["service_code_pct"] = 0.0

        if "description" in mapped:
            desc_col = mapped["description"]
            metrics["unique_descriptions"] = int(df[desc_col].dropna().nunique())
            desc_missing = int(df[desc_col].isna().sum())
            metrics["missing_description_count"] = desc_missing
            metrics["missing_description_pct"] = round(float((desc_missing / len(df)) * 100), 4)
        else:
            metrics["unique_descriptions"] = 0
            metrics["missing_description_count"] = None
            metrics["missing_description_pct"] = None

        # Countries
        if "country" in mapped:
            metrics["unique_countries"] = int(df[mapped["country"]].dropna().nunique())
            metrics["top_country"] = (
                str(df[mapped["country"]].value_counts().index[0])
                if not df[mapped["country"]].empty
                else None
            )
        else:
            metrics["unique_countries"] = 0
            metrics["top_country"] = None

        # Quantity checks
        if "quantity" in mapped:
            qty_col = mapped["quantity"]
            qty_num = pd.to_numeric(df[qty_col], errors="coerce")
            metrics["invalid_numeric_quantity"] = int(qty_num.isna().sum())
            metrics["non_positive_quantity_count"] = int((qty_num <= 0).sum())
            metrics["non_positive_quantity_pct"] = round(float(((qty_num <= 0).sum() / len(df)) * 100), 4)
            valid_qty = qty_num.dropna()
            if len(valid_qty) > 0:
                metrics["quantity_min"] = float(valid_qty.min())
                metrics["quantity_max"] = float(valid_qty.max())
                metrics["quantity_mean"] = round(float(valid_qty.mean()), 2)
                metrics["quantity_median"] = round(float(valid_qty.median()), 2)
                metrics["total_quantity_sum"] = float(valid_qty.sum())

        # Price checks
        if "unit_price" in mapped:
            price_col = mapped["unit_price"]
            price_num = pd.to_numeric(df[price_col], errors="coerce")
            metrics["invalid_numeric_unit_price"] = int(price_num.isna().sum())
            metrics["non_positive_unit_price_count"] = int((price_num <= 0).sum())
            metrics["non_positive_unit_price_pct"] = round(float(((price_num <= 0).sum() / len(df)) * 100), 4)
            valid_price = price_num.dropna()
            if len(valid_price) > 0:
                metrics["unit_price_min"] = float(valid_price.min())
                metrics["unit_price_max"] = float(valid_price.max())
                metrics["unit_price_mean"] = round(float(valid_price.mean()), 4)
                metrics["unit_price_median"] = round(float(valid_price.median()), 4)

        # Revenue consistency check
        if "quantity" in mapped and "unit_price" in mapped:
            calc_rev = qty_num * price_num
            metrics["calculated_gross_revenue"] = round(float(calc_rev.sum()), 2)
            if "total_revenue" in mapped:
                given_rev = pd.to_numeric(df[mapped["total_revenue"]], errors="coerce")
                diff = ~np.isclose(calc_rev.fillna(0), given_rev.fillna(0), rtol=1e-4, atol=1e-3)
                metrics["revenue_mismatch_count"] = int(diff.sum())
                metrics["revenue_mismatch_pct"] = round(float((diff.sum() / len(df)) * 100), 4)
            else:
                metrics["revenue_mismatch_count"] = 0
                metrics["revenue_mismatch_pct"] = 0.0

        # Date coverage and parsing
        if "invoice_date" in mapped:
            date_col = mapped["invoice_date"]
            parsed_dates = pd.to_datetime(df[date_col], errors="coerce")
            metrics["invalid_dates_count"] = int(parsed_dates.isna().sum())
            valid_dates = parsed_dates.dropna()
            if len(valid_dates) > 0:
                min_d = valid_dates.min()
                max_d = valid_dates.max()
                metrics["min_date"] = min_d.isoformat()
                metrics["max_date"] = max_d.isoformat()
                span_days = int((max_d - min_d).total_seconds() / 86400)
                metrics["date_span_days"] = span_days
                metrics["date_span_months"] = round(span_days / 30.44, 1)
            else:
                metrics["min_date"] = None
                metrics["max_date"] = None
                metrics["date_span_days"] = 0
                metrics["date_span_months"] = 0.0
        else:
            metrics["invalid_dates_count"] = 0
            metrics["min_date"] = None
            metrics["max_date"] = None
            metrics["date_span_days"] = 0
            metrics["date_span_months"] = 0.0

        return metrics

    def _generate_readable_summary(
        self,
        file_metadata: Dict[str, Any],
        schema_info: Dict[str, Any],
        quality_metrics: Dict[str, Any],
        suitability: Dict[str, Any],
    ) -> str:
        """Generates clear, human-readable Markdown summary report."""
        lines = [
            f"# Retail Dataset Profiling & Analytical Suitability Assessment",
            f"",
            f"**File:** `{file_metadata.get('filename')}` ({file_metadata.get('size_formatted')})  ",
            f"**Total Records Profiled:** {quality_metrics.get('total_rows', 0):,} rows | **Total Columns:** {quality_metrics.get('total_columns', 0)}  ",
            f"**Excel Sheets:** {file_metadata.get('sheet_names') if file_metadata.get('is_excel') else 'N/A (CSV)'}  ",
            f"",
            f"---",
            f"",
            f"## 1. Canonical Schema Mapping",
            f"",
            f"| Canonical Field | Source Column | Status | Confidence |",
            f"| :--- | :--- | :--- | :--- |",
        ]

        mapped = schema_info.get("mapped_columns", {})
        conf = schema_info.get("mapping_confidence", {})

        for field in ["invoice_no", "stock_code", "description", "quantity", "invoice_date", "unit_price", "customer_id", "country"]:
            if field in mapped:
                lines.append(f"| `{field}` | `{mapped[field]}` | ✅ Mapped | {int(conf.get(field, 1.0) * 100)}% |")
            else:
                lines.append(f"| `{field}` | *None* | ❌ Missing | 0% |")

        lines.extend([
            f"",
            f"**Unmapped Source Columns:** {schema_info.get('unmapped_columns') or 'None'}  ",
            f"",
            f"---",
            f"",
            f"## 2. Data Quality & Distribution Metrics",
            f"",
            f"- **Unique Invoices:** {quality_metrics.get('unique_invoices', 0):,} (Multi-item baskets: {(quality_metrics.get('multi_item_invoice_pct') or 0.0):.1f}%)",
            f"- **Unique Customers:** {quality_metrics.get('unique_customers', 0):,} (Missing Customer IDs: {quality_metrics.get('missing_customer_id_count') or 0:,} / {(quality_metrics.get('missing_customer_id_pct') or 0.0):.2f}%)",
            f"- **Unique Products / SKUs:** {quality_metrics.get('unique_stock_codes', 0):,} (Service / postage items: {quality_metrics.get('service_code_rows') or 0:,})",
            f"- **Cancellations ('C' prefix):** {quality_metrics.get('cancellation_rows') or 0:,} rows ({(quality_metrics.get('cancellation_pct') or 0.0):.2f}%)",
            f"- **Non-Positive Quantities:** {quality_metrics.get('non_positive_quantity_count') or 0:,} rows ({(quality_metrics.get('non_positive_quantity_pct') or 0.0):.2f}%)",
            f"- **Non-Positive Unit Prices:** {quality_metrics.get('non_positive_unit_price_count') or 0:,} rows ({(quality_metrics.get('non_positive_unit_price_pct') or 0.0):.2f}%)",
            f"- **Exact Duplicate Rows:** {quality_metrics.get('exact_duplicate_rows') or 0:,} rows ({(quality_metrics.get('exact_duplicate_pct') or 0.0):.2f}%)",
            f"- **Date Range:** {quality_metrics.get('min_date')} to {quality_metrics.get('max_date')} ({quality_metrics.get('date_span_days') or 0} days / {(quality_metrics.get('date_span_months') or 0.0)} months)",
            f"",
            f"---",
            f"",
            f"## 3. Analytical Workload Suitability Assessments",
            f"",
            f"| Analytical Workload | Status | Assessment Summary |",
            f"| :--- | :--- | :--- |",
        ])

        status_emoji = {
            "SUPPORTED": "🟢 SUPPORTED",
            "CONDITIONALLY_SUPPORTED": "🟡 CONDITIONALLY SUPPORTED",
            "UNSUPPORTED": "🔴 UNSUPPORTED",
        }

        for task, eval_data in suitability.items():
            task_clean = task.replace("_", " ").title()
            st = eval_data.get("status", "UNSUPPORTED")
            emoji_st = status_emoji.get(st, st)
            summ = eval_data.get("summary", "")
            lines.append(f"| **{task_clean}** | {emoji_st} | {summ} |")

        lines.extend([
            f"",
            f"### Key Analytical Risks & Leakage Guardrails",
            f"",
        ])

        for task, eval_data in suitability.items():
            warns = eval_data.get("warnings_and_leakage_risks", [])
            if warns:
                task_clean = task.replace("_", " ").title()
                lines.append(f"- **{task_clean}:**")
                for w in warns:
                    lines.append(f"  - ⚠️ {w}")

        return "\n".join(lines)

    def _save_reports(
        self, full_report: Dict[str, Any], filename: str, readable_summary: str
    ):
        """Saves JSON and Markdown reports to outputs/profiling/."""
        safe_name = Path(filename).stem
        json_path = settings.PROFILING_DIR / f"{safe_name}_profile.json"
        md_path = settings.PROFILING_DIR / f"{safe_name}_profile.md"
        latest_json_path = settings.PROFILING_DIR / "latest_profile.json"

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(full_report, f, indent=2)

        with open(latest_json_path, "w", encoding="utf-8") as f:
            json.dump(full_report, f, indent=2)

        with open(md_path, "w", encoding="utf-8") as f:
            f.write(readable_summary)
