"""
Suitability Assessment and Capability Registry Engine for Arbitrary Datasets.
Independently evaluates dataset suitability and feasibility for analytical workloads:
1. Preprocessing and data quality
2. Descriptive statistics and exploratory data analysis (EDA)
3. Product or entity frequency and sales analysis
4. Customer RFM segmentation
5. Repeat-purchase prediction (with data leakage guardrails)
6. Apriori market basket analysis
7. Star-schema warehousing
8. OLAP multidimensional analysis
9. Correlation analysis
10. Time-series analysis
11. K-Means clustering & customer segmentation
12. Supervised classification
13. Supervised regression
14. Unsupervised clustering
"""

from typing import Dict, List, Optional, Any
from enum import Enum
import pandas as pd
import numpy as np


class SuitabilityStatus(str, Enum):
    SUPPORTED = "Supported"
    SUPPORTED_WITH_LIMITATIONS = "Supported with limitations"
    CONDITIONALLY_SUPPORTED = "Supported with limitations"  # Backward compatibility alias
    NOT_SUPPORTED = "Not supported"
    UNSUPPORTED = "Not supported"  # Backward compatibility alias
    NEEDS_USER_CONFIRMATION = "Needs user confirmation"


def _safe_val(metrics: Dict[str, Any], key: str, default: float = 0.0) -> float:
    """Safely extracts a numeric value from metrics, guarding against None or missing keys."""
    v = metrics.get(key)
    if v is None:
        return default
    try:
        return float(v)
    except (ValueError, TypeError):
        return default


def _format_eval_item(
    status: SuitabilityStatus,
    summary: str,
    columns_used: List[str],
    missing_required: List[str],
    data_quality_issues: List[str],
    remedy_recommendations: List[str],
) -> Dict[str, Any]:
    """Helper to return standardized 5-explanation feasibility items with backward-compatible aliases."""
    return {
        "status": status.value,
        "summary": summary,
        "columns_used": columns_used,
        "missing_required": missing_required,
        "data_quality_issues": data_quality_issues,
        "remedy_recommendations": remedy_recommendations,
        # Backward-compatible fields
        "prerequisites_met": columns_used,
        "missing_prerequisites": missing_required,
        "warnings_and_leakage_risks": data_quality_issues,
        "recommendations": remedy_recommendations,
    }


class SuitabilityEvaluator:
    """Evaluates feasibility and analytical suitability for arbitrary datasets."""

    @staticmethod
    def evaluate_all(
        df: pd.DataFrame,
        mapped_cols: Dict[str, str],
        quality_metrics: Dict[str, Any],
        include_capability_registry: bool = False,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Runs comprehensive suitability evaluations for analytical capabilities.
        Returns the 8 core workloads by default for strict benchmark compatibility.
        """
        evaluations = {
            "preprocessing_and_data_quality": SuitabilityEvaluator.eval_preprocessing(
                df, mapped_cols, quality_metrics
            ),
            "exploratory_data_analysis": SuitabilityEvaluator.eval_eda(
                df, mapped_cols, quality_metrics
            ),
            "product_frequency_and_sales": SuitabilityEvaluator.eval_product_sales(
                df, mapped_cols, quality_metrics
            ),
            "customer_rfm_segmentation": SuitabilityEvaluator.eval_rfm(
                df, mapped_cols, quality_metrics
            ),
            "repeat_purchase_prediction": SuitabilityEvaluator.eval_repeat_prediction(
                df, mapped_cols, quality_metrics
            ),
            "market_basket_analysis_apriori": SuitabilityEvaluator.eval_market_basket(
                df, mapped_cols, quality_metrics
            ),
            "star_schema_warehousing": SuitabilityEvaluator.eval_star_schema(
                df, mapped_cols, quality_metrics
            ),
            "olap_multidimensional_analysis": SuitabilityEvaluator.eval_olap(
                df, mapped_cols, quality_metrics
            ),
        }
        if include_capability_registry:
            extended = SuitabilityEvaluator.evaluate_capability_registry(df, mapped_cols, quality_metrics)
            evaluations.update(extended)
        return evaluations

    @staticmethod
    def evaluate_capability_registry(
        df: pd.DataFrame,
        mapped_cols: Dict[str, str],
        quality_metrics: Dict[str, Any],
    ) -> Dict[str, Dict[str, Any]]:
        """
        Comprehensive capability registry evaluating all 13 analytical workloads
        (EDA, correlation, time-series, product, RFM, K-Means, repeat purchase, Apriori,
        classification, regression, clustering, star schema, OLAP).
        """
        return {
            "descriptive_statistics_eda": SuitabilityEvaluator.eval_eda(
                df, mapped_cols, quality_metrics
            ),
            "correlation_analysis": SuitabilityEvaluator.eval_correlation(
                df, mapped_cols, quality_metrics
            ),
            "time_series_analysis": SuitabilityEvaluator.eval_time_series(
                df, mapped_cols, quality_metrics
            ),
            "product_sales_analysis": SuitabilityEvaluator.eval_product_sales(
                df, mapped_cols, quality_metrics
            ),
            "customer_rfm_segmentation": SuitabilityEvaluator.eval_rfm(
                df, mapped_cols, quality_metrics
            ),
            "kmeans_clustering": SuitabilityEvaluator.eval_kmeans(
                df, mapped_cols, quality_metrics
            ),
            "repeat_purchase_prediction": SuitabilityEvaluator.eval_repeat_prediction(
                df, mapped_cols, quality_metrics
            ),
            "market_basket_apriori": SuitabilityEvaluator.eval_market_basket(
                df, mapped_cols, quality_metrics
            ),
            "classification": SuitabilityEvaluator.eval_classification(
                df, mapped_cols, quality_metrics
            ),
            "regression": SuitabilityEvaluator.eval_regression(
                df, mapped_cols, quality_metrics
            ),
            "clustering": SuitabilityEvaluator.eval_clustering(
                df, mapped_cols, quality_metrics
            ),
            "star_schema_warehousing": SuitabilityEvaluator.eval_star_schema(
                df, mapped_cols, quality_metrics
            ),
            "olap_multidimensional_analysis": SuitabilityEvaluator.eval_olap(
                df, mapped_cols, quality_metrics
            ),
        }

    @staticmethod
    def eval_preprocessing(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        core_fields = [
            "invoice_no", "stock_code", "description", "quantity",
            "invoice_date", "unit_price", "customer_id", "country"
        ]
        present = [mapped[f] for f in core_fields if f in mapped]
        missing = [f for f in core_fields if f not in mapped]

        warnings: List[str] = []
        recs: List[str] = []

        # If primary transaction identifiers are present
        if "invoice_no" in mapped and "stock_code" in mapped:
            if len(missing) == 0:
                status = SuitabilityStatus.SUPPORTED
                summary = "Fully supported: Dataset contains complete canonical retail identifiers, timestamps, and measures for standard 11-step cleaning."
            elif "customer_id" in missing and len(missing) <= 2:
                status = SuitabilityStatus.SUPPORTED
                summary = "Supported: Point-of-sale store dataset without customer accounts. Assigned GUEST customer identifier to maintain complete transaction integrity."
            else:
                status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
                summary = f"Supported with limitations: Missing {len(missing)} fields ({missing}). Adaptive cleaning will execute without retail-specific dependencies."
        elif len(df) >= 1 and df.shape[1] >= 1:
            status = SuitabilityStatus.SUPPORTED
            summary = "Supported: Non-retail tabular dataset. Universal cleaning will normalize column headers, cast data types, remove exact duplicates, and impute missing values."
        else:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Uploaded file contains zero rows or columns."

        if _safe_val(metrics, "missing_customer_id_pct", 0) > 15:
            warnings.append(
                f"High proportion of missing customer IDs ({_safe_val(metrics, 'missing_customer_id_pct', 0):.2f}%)."
            )
        if _safe_val(metrics, "cancellation_rows", 0) > 0:
            recs.append(
                f"Identified {int(_safe_val(metrics, 'cancellation_rows', 0))} cancellation rows (e.g. invoice starting with 'C'). Cleaning can exclude them to prevent net revenue distortion."
            )

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=present if present else list(df.columns[:5]),
            missing_required=missing if ("invoice_no" in mapped or "stock_code" in mapped) else [],
            data_quality_issues=warnings,
            remedy_recommendations=recs,
        )

    @staticmethod
    def eval_eda(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        reqs = ["invoice_date", "quantity", "unit_price"]
        present = [f for f in reqs if f in mapped]
        used_cols = list(df.columns) if not df.empty else [mapped[f] for f in present]
        warnings: List[str] = []
        recs: List[str] = []

        if "invoice_date" in mapped and ("quantity" in mapped or "unit_price" in mapped or "total_revenue" in mapped):
            status = SuitabilityStatus.SUPPORTED
            summary = "Supported: Can compute distributions, missingness patterns, descriptive statistics, and univariate/bivariate breakdowns."
        elif not df.empty and len(df) < 5:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = f"Supported with limitations: Extremely small sample size ({len(df)} rows). Statistical summary metrics will have low statistical significance."
            warnings.append(f"Sample size ({len(df)} rows) is very low for distributional modeling.")
        elif not df.empty or len(present) > 0:
            status = SuitabilityStatus.SUPPORTED
            summary = "Supported: Can compute descriptive statistics, frequency distributions, and feature summaries."
        else:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Empty dataset cannot be explored."

        recs.append("Compute 5-number summaries, frequency histograms, and correlation matrices across valid numeric features.")
        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used_cols,
            missing_required=[],
            data_quality_issues=warnings,
            remedy_recommendations=recs,
        )

    @staticmethod
    def eval_product_sales(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        item_col = mapped.get("stock_code") or mapped.get("description")
        price_col = mapped.get("unit_price")
        qty_col = mapped.get("quantity")
        rev_col = mapped.get("total_revenue")

        used = [c for c in [item_col, price_col, qty_col, rev_col] if c]
        missing = []
        if not item_col:
            missing.append("stock_code or description")

        if item_col and (qty_col or rev_col or price_col):
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: Can evaluate top products by revenue, unit volume, and transaction frequency using '{item_col}'."
        elif item_col:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = f"Supported with limitations: Product identifier '{item_col}' is present, but monetary/volume metrics are absent. Frequency ranking only."
        else:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Missing product or item identifier column."
            missing.append("item or product identifier")

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=[],
            remedy_recommendations=["Include product SKU/name along with purchase quantity to analyze sales velocity."],
        )

    @staticmethod
    def eval_rfm(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        cust_col = mapped.get("customer_id")
        date_col = mapped.get("invoice_date")
        qty_col = mapped.get("quantity")
        price_col = mapped.get("unit_price")
        rev_col = mapped.get("total_revenue")

        used = [c for c in [cust_col, date_col, qty_col, price_col, rev_col] if c]
        missing = []

        if not cust_col:
            missing.append("customer_id")
        if not date_col:
            missing.append("invoice_date")
        if not rev_col and not (qty_col and price_col):
            missing.append("monetary measure (total_revenue or unit_price * quantity)")

        cust_series = df[cust_col] if (cust_col and cust_col in df.columns) else pd.Series(dtype=object)
        n_cust = int(metrics.get("unique_customers", cust_series.dropna().nunique()))
        is_only_guest = False
        if not cust_series.dropna().empty:
            unique_vals = set(cust_series.dropna().astype(str).unique())
            if unique_vals.issubset({"GUEST", "UNKNOWN", "ANONYMOUS", "None", "nan"}):
                is_only_guest = True

        if not cust_col or not date_col or is_only_guest or (n_cust <= 1 and not cust_series.empty):
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Customer identifier is missing or contains only anonymous guest transactions. Cannot perform customer-level RFM segmentation."
            if is_only_guest or not cust_col:
                missing.append("customer_id")
        elif missing:  # Missing monetary measure
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = "Supported with limitations: Monetary measure is unavailable. Only Recency-Frequency (RF) segmentation can be performed."
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = "Supported: Full RFM segmentation possible across unique customers."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=[],
            remedy_recommendations=["Ensure customer account IDs, timestamps, and line totals are captured at checkout."],
        )

    @staticmethod
    def eval_repeat_prediction(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        cust_col = mapped.get("customer_id")
        date_col = mapped.get("invoice_date")
        used = [c for c in [cust_col, date_col] if c]
        missing = []
        if not cust_col:
            missing.append("customer_id")
        if not date_col:
            missing.append("invoice_date")

        date_span = float(metrics.get("date_span_days", 0.0))

        if not cust_col or not date_col:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Requires customer identifier and invoice timestamp to construct customer purchase trajectories."
        elif date_span < 60:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = f"Not supported: Date span is only {date_span:.0f} days. Minimum 60-90 days required to construct a 30-day forward prediction window without temporal leakage."
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: Sufficient historical date span ({date_span:.0f} days) to train ML classifiers without data leakage."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=["LEAKAGE RISK: Look-ahead temporal data leakage if features incorporate future transaction observations."],
            remedy_recommendations=["Collect at least 6 months of customer transaction history."],
        )

    @staticmethod
    def eval_market_basket(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        inv_col = mapped.get("invoice_no")
        item_col = mapped.get("stock_code") or mapped.get("description")
        used = [c for c in [inv_col, item_col] if c]
        missing = []
        if not inv_col:
            missing.append("invoice_no / transaction_id")
        if not item_col:
            missing.append("stock_code / product_id")

        if not inv_col or not item_col:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Apriori market basket analysis requires transaction-level records with transaction ID and product identifier."
        else:
            pct_multi = float(metrics.get("multi_item_invoice_pct") if metrics.get("multi_item_invoice_pct") is not None else metrics.get("pct_invoices_multi_item", 0.0))
            if pct_multi == 0.0:
                status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
                summary = "Supported with limitations: Low proportion of multi-item baskets (0.0%). Most invoices contain only 1 SKU, reducing association rule generation power."
            else:
                status = SuitabilityStatus.SUPPORTED
                summary = f"Supported: {pct_multi:.1f}% of transactions contain multiple items. Suitable for frequent itemset mining and association rules (Support, Confidence, Lift)."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=[],
            remedy_recommendations=["Filter non-product service charges (postage, bank fees) before generating rules."],
        )

    @staticmethod
    def eval_star_schema(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        dimensions = {
            "dim_date": "invoice_date" in mapped,
            "dim_product": "stock_code" in mapped,
            "dim_customer": "customer_id" in mapped,
            "dim_geography": "country" in mapped,
            "fact_sales": ("quantity" in mapped and "unit_price" in mapped) or "total_revenue" in mapped,
        }
        used = [mapped[k] for k in ["invoice_date", "stock_code", "customer_id", "country", "quantity", "unit_price", "total_revenue"] if k in mapped]
        missing = [dim for dim, present in dimensions.items() if not present]

        if not dimensions["fact_sales"] or not dimensions["dim_product"]:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Fundamental fact table measures or product dimension keys are missing."
        elif not dimensions["dim_customer"] or not dimensions["dim_date"]:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = "Supported with limitations: Can build partial star schema without complete customer or date dimensions."
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = "Supported: Full star-schema warehouse can be implemented (dim_date, dim_product, dim_customer, dim_geography, and fact_sales)."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=[],
            remedy_recommendations=["Assign surrogate integer primary keys to dimension tables."],
        )

    @staticmethod
    def eval_olap(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        reqs = ["invoice_date", "stock_code", "country", "quantity", "unit_price"]
        used = [mapped[f] for f in reqs if f in mapped]
        missing = [f for f in reqs if f not in mapped]

        if len(missing) >= 3:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = f"Not supported: OLAP requires multiple dimensions and additive measures. Missing: {missing}."
        elif missing:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = f"Supported with limitations: Partial OLAP cube can be formed along available dimensions ({used})."
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = "Supported: Multi-dimensional roll-up, drill-down, slice, dice, and pivot operations supported across Date, Product, Customer, and Geography."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=[],
            remedy_recommendations=["Extract calendar hierarchy (year, quarter, month, day) from invoice_date."],
        )

    @staticmethod
    def eval_correlation(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and df[c].nunique() > 1]
        n_rows = len(df)

        if len(num_cols) < 2:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Correlation analysis requires at least 2 distinct continuous numeric columns with non-zero variance."
            missing = ["At least 2 continuous numeric variables"]
        elif n_rows < 5:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = f"Supported with limitations: Only {n_rows} observations. Sample size is too small for statistically significant Pearson or Spearman correlation."
            missing = []
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: {len(num_cols)} continuous numeric features available ({', '.join(num_cols[:4])}) for pairwise Pearson and Spearman correlation analysis."
            missing = []

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=num_cols,
            missing_required=missing,
            data_quality_issues=["Non-linear relationships or extreme outliers may distort Pearson r coefficients"],
            remedy_recommendations=["Standardize continuous variables and examine Spearman rank correlation for skewed distributions."],
        )

    @staticmethod
    def eval_time_series(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        date_col = mapped.get("invoice_date")
        if not date_col:
            # Check if any column is datetime
            for c in df.columns:
                if pd.api.types.is_datetime64_any_dtype(df[c]) or "date" in c.lower() or "time" in c.lower():
                    date_col = c
                    break

        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
        used = [c for c in [date_col] + num_cols[:2] if c]
        missing = []
        if not date_col:
            missing.append("timestamp / date column")
        if not num_cols:
            missing.append("numeric measure")

        if not date_col or not num_cols:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Time-series analysis requires a valid datetime timestamp and at least one numeric measure."
        else:
            unique_dates = df[date_col].nunique() if date_col in df.columns else 0
            if unique_dates < 3 or len(df) < 5:
                status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
                summary = f"Supported with limitations: Only {unique_dates} distinct timestamps. Trend, seasonality, and ARIMA forecasting will be limited."
            else:
                status = SuitabilityStatus.SUPPORTED
                summary = f"Supported: Time-series analysis feasible along '{date_col}' with measures ({', '.join(num_cols[:3])})."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=used,
            missing_required=missing,
            data_quality_issues=["Irregular timestamp intervals or missing date gaps may require resampling"],
            remedy_recommendations=["Resample time series to uniform daily or monthly frequencies."],
        )

    @staticmethod
    def eval_kmeans(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and df[c].nunique() > 1]
        n_rows = len(df)
        missing = []

        if len(num_cols) < 2:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: K-Means clustering requires at least two continuous numerical features with non-zero variance."
            missing.append("At least 2 numerical features")
        elif n_rows < 10:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = f"Supported with limitations: Only {n_rows} rows in dataset. K-Means clustering typically requires >= 20 observations for stable centroids."
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: K-Means segmentation feasible across {len(num_cols)} numerical features ({', '.join(num_cols[:4])}) with {n_rows:,} records."

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=num_cols,
            missing_required=missing,
            data_quality_issues=["K-Means is sensitive to feature scaling and extreme outliers"],
            remedy_recommendations=["Apply StandardScaler or RobustScaler, and use Elbow / Silhouette analysis to select optimal k."],
        )

    @staticmethod
    def eval_classification(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        # Search for potential target
        target_candidates = []
        for c in df.columns:
            name_lower = c.lower()
            n_unq = df[c].nunique(dropna=True)
            if any(k in name_lower for k in ["target", "label", "churn", "status", "class", "outcome", "repeat"]):
                target_candidates.append(c)
            elif n_unq == 2 and len(df) >= 10:
                target_candidates.append(c)

        feature_cols = [c for c in df.columns if c not in target_candidates]

        if len(target_candidates) == 1 and len(df) >= 15:
            target_col = target_candidates[0]
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: Potential target '{target_col}' detected with {df[target_col].nunique()} distinct classes and {len(feature_cols)} predictor features."
            missing = []
        elif len(target_candidates) > 1:
            status = SuitabilityStatus.NEEDS_USER_CONFIRMATION
            summary = f"Needs user confirmation: Multiple candidate target columns detected ({target_candidates}). User confirmation required to designate the target label."
            missing = ["Explicit target column designation"]
        elif any(df[c].nunique(dropna=True) <= 5 for c in df.columns) and len(df) >= 15:
            low_card_cols = [c for c in df.columns if 2 <= df[c].nunique(dropna=True) <= 5]
            status = SuitabilityStatus.NEEDS_USER_CONFIRMATION
            summary = f"Needs user confirmation: Discrete columns detected ({low_card_cols[:3]}). User must confirm whether one of these represents the classification target."
            missing = ["Target column designation"]
        else:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: No discrete categorical or binary target variable found, or sample size < 15."
            missing = ["Categorical target column (2+ classes)"]

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=list(df.columns),
            missing_required=missing,
            data_quality_issues=["Severe class imbalance may require stratified sampling or SMOTE"],
            remedy_recommendations=["Designate the target column and ensure at least 10 instances per class."],
        )

    @staticmethod
    def eval_regression(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and df[c].nunique() > 1]
        n_rows = len(df)

        target_candidates = []
        for c in num_cols:
            name_lower = c.lower()
            if any(k in name_lower for k in ["target", "label", "outcome", "y", "sales", "revenue", "price", "amount"]):
                target_candidates.append(c)

        if len(num_cols) < 2 or n_rows < 10:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = f"Not supported: Supervised regression requires at least 1 numeric target and 1 predictor with >= 10 rows. Found {len(num_cols)} numeric columns, {n_rows} rows."
            missing = ["At least 2 numeric variables", "Minimum 10 rows"]
        elif len(target_candidates) == 1:
            target_col = target_candidates[0]
            predictors = [c for c in num_cols if c != target_col]
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: Continuous target '{target_col}' detected with {len(predictors)} numerical predictor features."
            missing = []
        else:
            status = SuitabilityStatus.NEEDS_USER_CONFIRMATION
            summary = f"Needs user confirmation: Multiple continuous numeric columns detected ({', '.join(num_cols[:4])}). User confirmation required to designate the dependent regression target."
            missing = ["Target variable designation"]

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=num_cols,
            missing_required=missing,
            data_quality_issues=["Multicollinearity among predictors may inflate variance of regression coefficients"],
            remedy_recommendations=["Designate target variable and evaluate VIF (Variance Inflation Factor) across predictors."],
        )

    @staticmethod
    def eval_clustering(
        df: pd.DataFrame, mapped: Dict[str, str], metrics: Dict[str, Any]
    ) -> Dict[str, Any]:
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and df[c].nunique() > 1]
        n_rows = len(df)

        if len(num_cols) < 2:
            status = SuitabilityStatus.NOT_SUPPORTED
            summary = "Not supported: Unsupervised clustering requires at least 2 continuous numerical features."
            missing = ["At least 2 numeric features"]
        elif n_rows < 10:
            status = SuitabilityStatus.SUPPORTED_WITH_LIMITATIONS
            summary = f"Supported with limitations: Only {n_rows} rows. Sample size is too small for distinct cluster partition validation."
            missing = []
        else:
            status = SuitabilityStatus.SUPPORTED
            summary = f"Supported: Unsupervised clustering (K-Means, DBSCAN, Agglomerative) feasible across {len(num_cols)} numeric features."
            missing = []

        return _format_eval_item(
            status=status,
            summary=summary,
            columns_used=num_cols,
            missing_required=missing,
            data_quality_issues=["Curse of dimensionality if number of features exceeds observation count"],
            remedy_recommendations=["Apply PCA dimensionality reduction if feature count > 10."],
        )
