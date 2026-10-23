"""
Column Role Detection and Semantic Type Inference.
Infers semantic roles (identifiers, metrics, timestamps, categoricals, targets)
from column names, data types, cardinality, and distribution patterns.
Treats inferences as suggestions, allowing user overrides.
"""

from typing import Dict, List, Optional, Any, Union
import re
import pandas as pd
import numpy as np


# Semantic role definitions
ROLE_PRIMARY_ID = "primary_identifier"
ROLE_CUSTOMER_ID = "customer_identifier"
ROLE_TRANSACTION_ID = "transaction_identifier"
ROLE_PRODUCT_ID = "product_identifier"
ROLE_TIMESTAMP = "timestamp"
ROLE_MONETARY = "monetary_measure"
ROLE_QUANTITY = "quantity_measure"
ROLE_CONTINUOUS_NUMERIC = "continuous_numeric"
ROLE_CATEGORICAL_DIM = "categorical_dimension"
ROLE_GEOGRAPHIC = "geographic_dimension"
ROLE_BINARY_FLAG = "binary_flag"
ROLE_POTENTIAL_TARGET = "potential_target"
ROLE_TEXT_DESCRIPTION = "text_description"
ROLE_CONSTANT = "constant_column"


class ColumnRoleDetector:
    """Detects and suggests semantic analytical roles for arbitrary dataset columns."""

    @staticmethod
    def infer_column_roles(df: pd.DataFrame, custom_overrides: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Any]]:
        """
        Analyzes a DataFrame and returns inferred roles, confidence scores, and reasoning for each column.
        
        Args:
            df: Input DataFrame
            custom_overrides: Optional dictionary of {column_name: role} to override suggestions.
            
        Returns:
            Dictionary of {column_name: role_details_dict}
        """
        results = {}
        n_rows = len(df)
        overrides = custom_overrides or {}

        for col in df.columns:
            series = df[col]
            norm_name = re.sub(r"[^\w]", "", str(col).lower()).replace("_", "")
            dtype_str = str(series.dtype)
            valid_values = series.dropna()
            n_valid = len(valid_values)
            n_unique = int(series.nunique(dropna=True))

            # 1. Check for constant columns
            if n_unique <= 1 and n_rows > 1:
                results[col] = {
                    "suggested_role": ROLE_CONSTANT,
                    "confidence": 1.0,
                    "reasoning": f"Column has only {n_unique} distinct value (constant/degenerate).",
                    "data_type": dtype_str,
                    "is_constant": True,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 2. Check for Transaction / Invoice ID (excluding temporal columns like Transaction_Date)
            if any(k in norm_name for k in ["invoice", "invoiceno", "transaction", "transid", "transno", "receipt", "orderid", "orderno", "order", "basket", "bill", "tid", "cart", "ticket"]) and not any(d in norm_name for d in ["date", "time", "timestamp", "day", "month", "year", "total", "amount", "price", "status"]):
                results[col] = {
                    "suggested_role": ROLE_TRANSACTION_ID,
                    "confidence": 0.95,
                    "reasoning": "Header and cardinality pattern match retail/order transaction identifier.",
                    "data_type": dtype_str,
                    "is_constant": False,
                    "is_high_cardinality": (n_unique / max(n_rows, 1)) > 0.8,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 3. Check for Customer ID
            if any(k in norm_name for k in ["customer", "custid", "userid", "clientid", "memberid", "accountid"]):
                results[col] = {
                    "suggested_role": ROLE_CUSTOMER_ID,
                    "confidence": 0.95,
                    "reasoning": "Header matches customer account identifier.",
                    "data_type": dtype_str,
                    "is_constant": False,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 4. Check for Product / Item / SKU ID
            if any(k in norm_name for k in ["productid", "productcode", "sku", "stockcode", "itemid", "itemcode", "productname", "itemname", "product", "item", "article", "goods", "description", "merchandise"]) and not any(d in norm_name for d in ["date", "time", "price", "quantity", "qty", "revenue", "cost", "total", "amount"]):
                results[col] = {
                    "suggested_role": ROLE_PRODUCT_ID,
                    "confidence": 0.95,
                    "reasoning": "Header matches product SKU, item, or catalog identifier.",
                    "data_type": dtype_str,
                    "is_constant": False,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 5. Check for Date / Time column
            is_date = False
            if pd.api.types.is_datetime64_any_dtype(series):
                is_date = True
            elif any(k in norm_name for k in ["date", "time", "timestamp", "year", "month", "day", "createdat", "updatedat"]):
                # Try parsing sample
                try:
                    sample_non_null = valid_values.head(20).astype(str)
                    parsed = pd.to_datetime(sample_non_null, errors="coerce")
                    if parsed.notna().mean() >= 0.7:
                        is_date = True
                except Exception:
                    pass

            if is_date:
                results[col] = {
                    "suggested_role": ROLE_TIMESTAMP,
                    "confidence": 0.92,
                    "reasoning": "Temporal format detected (date/time/timestamp).",
                    "data_type": "datetime",
                    "is_constant": False,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 6. Check for Monetary Measure (Price, Revenue, Amount, Cost, Profit, Margin, INR, USD)
            if any(k in norm_name for k in ["price", "cost", "revenue", "amount", "sales", "fare", "rate", "fee", "profit", "margin", "inr", "usd"]):
                is_num = pd.api.types.is_numeric_dtype(series) or (
                    pd.to_numeric(valid_values.head(20), errors="coerce").notna().mean() >= 0.8
                )
                if is_num:
                    results[col] = {
                        "suggested_role": ROLE_MONETARY,
                        "confidence": 0.90,
                        "reasoning": "Numeric values with monetary or financial header keywords.",
                        "data_type": dtype_str,
                        "is_constant": False,
                        "is_high_cardinality": False,
                        "unique_count": n_unique,
                        "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                    }
                    if col in overrides:
                        results[col]["suggested_role"] = overrides[col]
                        results[col]["is_user_override"] = True
                    continue

            # 7. Check for Quantity Measure
            if any(k in norm_name for k in ["qty", "quantity", "units", "count", "items"]):
                is_num = pd.api.types.is_numeric_dtype(series) or (
                    pd.to_numeric(valid_values.head(20), errors="coerce").notna().mean() >= 0.8
                )
                if is_num:
                    results[col] = {
                        "suggested_role": ROLE_QUANTITY,
                        "confidence": 0.90,
                        "reasoning": "Numeric measure representing item or physical counts.",
                        "data_type": dtype_str,
                        "is_constant": False,
                        "is_high_cardinality": False,
                        "unique_count": n_unique,
                        "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                    }
                    if col in overrides:
                        results[col]["suggested_role"] = overrides[col]
                        results[col]["is_user_override"] = True
                    continue

            # 8. Check for Geographic Dimension
            if any(k in norm_name for k in ["country", "nation", "city", "region", "state", "province", "postalcode", "zip", "location", "territory"]):
                results[col] = {
                    "suggested_role": ROLE_GEOGRAPHIC,
                    "confidence": 0.88,
                    "reasoning": "Header and categorical values indicate geographic location.",
                    "data_type": dtype_str,
                    "is_constant": False,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 9. Check for Binary Flag / Potential Classification Target
            if n_unique == 2 and n_rows >= 5:
                results[col] = {
                    "suggested_role": ROLE_BINARY_FLAG,
                    "confidence": 0.85,
                    "reasoning": "Binary column with exactly 2 unique states (candidate target or boolean flag).",
                    "data_type": dtype_str,
                    "is_constant": False,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 10. Check for Generic Numeric (Continuous measure)
            if pd.api.types.is_numeric_dtype(series):
                is_target_name = any(k in norm_name for k in ["target", "label", "outcome", "y", "churn", "response"])
                role = ROLE_POTENTIAL_TARGET if is_target_name else ROLE_CONTINUOUS_NUMERIC
                results[col] = {
                    "suggested_role": role,
                    "confidence": 0.80 if is_target_name else 0.75,
                    "reasoning": "Continuous numeric measure suitable for regression, aggregation, or clustering.",
                    "data_type": dtype_str,
                    "is_constant": False,
                    "is_high_cardinality": False,
                    "unique_count": n_unique,
                    "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
                }
                if col in overrides:
                    results[col]["suggested_role"] = overrides[col]
                    results[col]["is_user_override"] = True
                continue

            # 11. Generic Categorical vs Primary Identifier vs Text Description
            uniqueness_ratio = n_unique / max(n_rows, 1)
            if uniqueness_ratio >= 0.95 and n_rows >= 5:
                role = ROLE_PRIMARY_ID
                reason = "High uniqueness ratio (>95%) indicating primary key or record identifier."
            elif n_unique <= 30 or uniqueness_ratio < 0.10:
                is_target_name = any(k in norm_name for k in ["target", "label", "class", "species", "category", "churn"])
                role = ROLE_POTENTIAL_TARGET if is_target_name else ROLE_CATEGORICAL_DIM
                reason = f"Low cardinality discrete categorical feature ({n_unique} unique classes)."
            else:
                role = ROLE_TEXT_DESCRIPTION
                reason = "Free text or high-cardinality nominal variable."

            results[col] = {
                "suggested_role": role,
                "confidence": 0.70,
                "reasoning": reason,
                "data_type": dtype_str,
                "is_constant": False,
                "is_high_cardinality": uniqueness_ratio > 0.8,
                "unique_count": n_unique,
                "missing_pct": round(float((series.isna().sum() / n_rows) * 100), 2) if n_rows > 0 else 0.0,
            }
            if col in overrides:
                results[col]["suggested_role"] = overrides[col]
                results[col]["is_user_override"] = True

        return results
