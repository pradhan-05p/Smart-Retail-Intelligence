"""
Exploratory Data Analysis (EDA) and Business Insights Engine.
Performs comprehensive multi-dimensional retail analytics across arbitrary tabular datasets.
Supports both customer-tracked datasets and POS store-register datasets.
"""

from typing import Dict, Optional, Any
import pandas as pd
import numpy as np

from src.analytics.dataset_resolver import DatasetResolver


def _key(value) -> str:
    """Group key as text; a NULL dimension member (e.g. the warehouse Unknown row) is 'Unknown'."""
    return str(value) if pd.notna(value) else "Unknown"


class EDAEngine:
    """Computes reproducible exploratory data analysis and retail business intelligence."""

    def __init__(self, df: pd.DataFrame, mappings: Optional[Dict[str, Optional[str]]] = None):
        self.df = df.copy()
        self.mappings = mappings or DatasetResolver.discover_column_roles(self.df)
        self._prepare_datetime_and_metrics()

    def _prepare_datetime_and_metrics(self):
        """Ensures temporal fields and numerical metrics are parsed."""
        date_col = self.mappings.get("date_col")
        if date_col and date_col in self.df.columns:
            if not pd.api.types.is_datetime64_any_dtype(self.df[date_col]):
                self.df[date_col] = pd.to_datetime(self.df[date_col], errors="coerce")

        rev_col = self.mappings.get("revenue_col")
        if rev_col and rev_col in self.df.columns:
            self.df[rev_col] = pd.to_numeric(self.df[rev_col], errors="coerce").fillna(0.0)

        qty_col = self.mappings.get("quantity_col")
        if qty_col and qty_col in self.df.columns:
            self.df[qty_col] = pd.to_numeric(self.df[qty_col], errors="coerce").fillna(0)

    def get_overview_kpis(self) -> Dict[str, Any]:
        """Calculates core business KPI aggregates."""
        rev_col = self.mappings.get("revenue_col")
        qty_col = self.mappings.get("quantity_col")
        trans_col = self.mappings.get("transaction_col")
        cust_col = self.mappings.get("customer_col")
        prod_col = self.mappings.get("product_col")
        date_col = self.mappings.get("date_col")

        total_rev = float(self.df[rev_col].sum()) if rev_col and rev_col in self.df.columns else 0.0
        total_qty = int(self.df[qty_col].sum()) if qty_col and qty_col in self.df.columns else 0

        # Unique transactions
        if trans_col and trans_col in self.df.columns:
            unique_orders = int(self.df[trans_col].nunique(dropna=True))
        else:
            unique_orders = len(self.df)

        # Unique customers
        has_customers = False
        unique_customers = 0
        if cust_col and cust_col in self.df.columns:
            valid_cust = self.df[cust_col].dropna()
            # Check if not all generic guest placeholders
            non_guest = valid_cust[~valid_cust.astype(str).str.startswith("GUEST_")]
            if len(non_guest) > 0:
                has_customers = True
                unique_customers = int(non_guest.nunique())
            else:
                unique_customers = int(valid_cust.nunique())

        # Unique products / SKUs
        sku_col = self.mappings.get("product_col")
        desc_col = self.mappings.get("description_col")
        distinct_skus = int(self.df[sku_col].nunique(dropna=True)) if sku_col and sku_col in self.df.columns else 0
        distinct_descriptions = int(self.df[desc_col].nunique(dropna=True)) if desc_col and desc_col in self.df.columns else distinct_skus
        unique_products = distinct_skus if distinct_skus > 0 else distinct_descriptions

        # Average Order Value (AOV)
        aov = round(total_rev / max(unique_orders, 1), 2)

        # Cancellations / returns still present in the loaded data are netted into the totals above
        cancel_mask = self._cancellation_mask()
        cancellation_lines = int(cancel_mask.sum())
        cancellation_revenue = float(self.df.loc[cancel_mask, rev_col].sum()) if rev_col and rev_col in self.df.columns else 0.0
        return_lines = int((self.df[qty_col] <= 0).sum()) if qty_col and qty_col in self.df.columns else 0

        # Temporal boundaries
        date_summary = {"available": False}
        if date_col and date_col in self.df.columns:
            valid_dates = self.df[date_col].dropna()
            if not valid_dates.empty:
                min_date = valid_dates.min()
                max_date = valid_dates.max()
                span_days = int((max_date - min_date).days) + 1
                date_summary = {
                    "available": True,
                    "date_column": date_col,
                    "start_date": min_date.strftime("%Y-%m-%d %H:%M:%S") if hasattr(min_date, "strftime") else str(min_date),
                    "end_date": max_date.strftime("%Y-%m-%d %H:%M:%S") if hasattr(max_date, "strftime") else str(max_date),
                    "total_days_span": span_days,
                }

        return {
            "total_revenue": round(total_rev, 2),
            "total_units_sold": total_qty,
            "total_transactions": unique_orders,
            "total_unique_products": unique_products,
            "distinct_skus": distinct_skus,
            "distinct_descriptions": distinct_descriptions,
            "has_customer_tracking": has_customers,
            "total_unique_customers": unique_customers if has_customers else "POS guest checkout (untracked)",
            "average_order_value": aov,
            "temporal_range": date_summary,
            "total_record_lines": len(self.df),
            "cancellation_lines": cancellation_lines,
            "cancellation_revenue": round(cancellation_revenue, 2),
            "non_positive_quantity_lines": return_lines,
            "cancellations_included": cancellation_lines > 0 or return_lines > 0,
        }

    def _cancellation_mask(self) -> pd.Series:
        """Lines flagged as cancellations (warehouse flag, else a 'C' invoice prefix)."""
        flag_col = self.mappings.get("cancellation_col")
        if flag_col and flag_col in self.df.columns:
            return self.df[flag_col].fillna(False).astype(bool)
        trans_col = self.mappings.get("transaction_col")
        if trans_col and trans_col in self.df.columns:
            return self.df[trans_col].astype(str).str.strip().str.upper().str.startswith("C")
        return pd.Series(False, index=self.df.index)

    def get_revenue_trends(self) -> Dict[str, Any]:
        """Calculates Monthly and Quarterly revenue trends with growth rates."""
        date_col = self.mappings.get("date_col")
        rev_col = self.mappings.get("revenue_col")
        trans_col = self.mappings.get("transaction_col")
        qty_col = self.mappings.get("quantity_col")

        if not date_col or date_col not in self.df.columns or self.df[date_col].isna().all():
            return {
                "available": False,
                "reason": "Timestamp column not detected or contains all missing values.",
                "monthly": [],
                "quarterly": [],
            }

        valid_df = self.df.dropna(subset=[date_col]).copy()
        if valid_df.empty:
            return {"available": False, "reason": "No valid timestamps found.", "monthly": [], "quarterly": []}

        # Monthly aggregation
        valid_df["period_month"] = valid_df[date_col].dt.strftime("%Y-%m")
        monthly_group = valid_df.groupby("period_month", as_index=False).agg(
            revenue=(rev_col, "sum") if rev_col else (date_col, "count"),
            orders=(trans_col, "nunique") if trans_col else (date_col, "count"),
            units=(qty_col, "sum") if qty_col else (date_col, "count"),
        ).sort_values("period_month")

        total_period_rev = float(monthly_group["revenue"].sum())
        monthly_records = []
        prev_rev = None
        prev_period = None
        for _, row in monthly_group.iterrows():
            rev = float(row["revenue"])
            ord_cnt = int(row["orders"])
            units = int(row["units"])
            aov = round(rev / max(ord_cnt, 1), 2)
            period = pd.Period(str(row["period_month"]), freq="M")
            # Growth is month-over-month only when the previous observed month is the calendar predecessor
            gap_before = prev_period is not None and (period - prev_period).n != 1
            growth_pct = round(((rev - prev_rev) / prev_rev) * 100, 2) if (prev_rev and prev_rev > 0 and not gap_before) else None
            prev_rev = rev
            prev_period = period

            monthly_records.append({
                "period": str(row["period_month"]),
                "revenue": round(rev, 2),
                "revenue_share_pct": round((rev / total_period_rev) * 100, 2) if total_period_rev else None,
                "orders": ord_cnt,
                "units_sold": units,
                "average_order_value": aov,
                "growth_rate_pct": growth_pct,
                "gap_before": gap_before,
            })

        # Quarterly aggregation
        valid_df["period_quarter"] = valid_df[date_col].dt.to_period("Q").astype(str)
        quarterly_group = valid_df.groupby("period_quarter", as_index=False).agg(
            revenue=(rev_col, "sum") if rev_col else (date_col, "count"),
            orders=(trans_col, "nunique") if trans_col else (date_col, "count"),
            units=(qty_col, "sum") if qty_col else (date_col, "count"),
        ).sort_values("period_quarter")

        quarterly_records = []
        prev_q_rev = None
        prev_q_period = None
        for _, row in quarterly_group.iterrows():
            rev = float(row["revenue"])
            ord_cnt = int(row["orders"])
            units = int(row["units"])
            aov = round(rev / max(ord_cnt, 1), 2)
            q_period = pd.Period(str(row["period_quarter"]), freq="Q")
            gap_before = prev_q_period is not None and (q_period - prev_q_period).n != 1
            growth_pct = round(((rev - prev_q_rev) / prev_q_rev) * 100, 2) if (prev_q_rev and prev_q_rev > 0 and not gap_before) else None
            prev_q_rev = rev
            prev_q_period = q_period

            quarterly_records.append({
                "period": str(row["period_quarter"]),
                "revenue": round(rev, 2),
                "revenue_share_pct": round((rev / total_period_rev) * 100, 2) if total_period_rev else None,
                "orders": ord_cnt,
                "units_sold": units,
                "average_order_value": aov,
                "growth_rate_pct": growth_pct,
                "gap_before": gap_before,
            })

        # Peak and slowest monthly performance
        peak_month = max(monthly_records, key=lambda x: x["revenue"]) if monthly_records else None
        slowest_month = min(monthly_records, key=lambda x: x["revenue"]) if monthly_records else None

        return {
            "available": True,
            "monthly_trends": monthly_records,
            "quarterly_trends": quarterly_records,
            "peak_month": peak_month,
            "slowest_month": slowest_month,
        }

    def get_top_products_and_categories(self, top_n: int = 10) -> Dict[str, Any]:
        """Calculates top products by revenue and volume, plus category breakdown."""
        # A product is its SKU (stock_code); per-line descriptions are used only when no SKU is mapped
        sku_col = self.mappings.get("product_col")
        name_col = self.mappings.get("product_name_col")
        if sku_col and sku_col in self.df.columns:
            prod_col = sku_col
        else:
            prod_col = self.mappings.get("description_col")
            sku_col = None
        if not (name_col and name_col in self.df.columns):
            name_col = None
        rev_col = self.mappings.get("revenue_col")
        qty_col = self.mappings.get("quantity_col")
        cat_col = self.mappings.get("category_col")

        if not prod_col or prod_col not in self.df.columns:
            return {
                "available": False,
                "reason": "Product identifier/name column not detected in dataset.",
                "top_by_revenue": [],
                "top_by_volume": [],
                "categories": [],
            }

        total_revenue = float(self.df[rev_col].sum()) if rev_col else 1.0
        total_units = int(self.df[qty_col].sum()) if qty_col else 1

        # Group by product
        agg_dict = {}
        if rev_col:
            agg_dict["total_revenue"] = (rev_col, "sum")
        if qty_col:
            agg_dict["units_sold"] = (qty_col, "sum")
        agg_dict["order_appearances"] = (rev_col or qty_col or prod_col, "size")
        prod_agg = dict(agg_dict)
        if name_col:
            prod_agg["product_name"] = (name_col, "first")

        # dropna=False keeps lines with a NULL key, so the shares add up to the total
        prod_group = self.df.groupby(prod_col, as_index=False, dropna=False).agg(**prod_agg)

        def _label(row) -> Dict[str, Any]:
            key = _key(row[prod_col])
            name = row.get("product_name") if name_col else None
            out = {"product": str(name) if pd.notna(name) else key}
            if sku_col:
                out["stock_code"] = key
            return out

        # Top by revenue
        top_by_rev = []
        if rev_col:
            sorted_rev = prod_group.sort_values("total_revenue", ascending=False).head(top_n)
            for _, row in sorted_rev.iterrows():
                r = float(row["total_revenue"])
                top_by_rev.append({
                    **_label(row),
                    "revenue": round(r, 2),
                    "revenue_share_pct": round((r / max(total_revenue, 1e-9)) * 100, 2),
                    "units_sold": int(row.get("units_sold", 0)),
                    "order_appearances": int(row["order_appearances"]),
                })

        # Top by volume
        top_by_vol = []
        if qty_col:
            sorted_vol = prod_group.sort_values("units_sold", ascending=False).head(top_n)
            for _, row in sorted_vol.iterrows():
                u = int(row["units_sold"])
                top_by_vol.append({
                    **_label(row),
                    "units_sold": u,
                    "volume_share_pct": round((u / max(total_units, 1)) * 100, 2),
                    "revenue": round(float(row.get("total_revenue", 0.0)), 2),
                    "order_appearances": int(row["order_appearances"]),
                })
        else:
            sorted_vol = prod_group.sort_values("order_appearances", ascending=False).head(top_n)
            total_apps = max(int(prod_group["order_appearances"].sum()), 1)
            for _, row in sorted_vol.iterrows():
                u = int(row["order_appearances"])
                top_by_vol.append({
                    **_label(row),
                    "units_sold": u,
                    "volume_share_pct": round((u / total_apps) * 100, 2),
                    "revenue": 0.0,
                    "order_appearances": u,
                })

        # Category breakdown
        categories = []
        if cat_col and cat_col in self.df.columns:
            cat_group = self.df.groupby(cat_col, as_index=False, dropna=False).agg(**agg_dict).sort_values("total_revenue" if rev_col else "order_appearances", ascending=False)
            for _, row in cat_group.iterrows():
                c_rev = float(row.get("total_revenue", 0.0))
                c_units = int(row.get("units_sold", 0))
                categories.append({
                    "category": _key(row[cat_col]),
                    "revenue": round(c_rev, 2),
                    "revenue_share_pct": round((c_rev / max(total_revenue, 1e-9)) * 100, 2),
                    "units_sold": c_units,
                    "order_appearances": int(row["order_appearances"]),
                })

        return {
            "available": True,
            "product_column": prod_col,
            "grouped_by": "stock_code" if sku_col else "description",
            "top_products_by_revenue": top_by_rev,
            "top_products_by_volume": top_by_vol,
            "category_distribution": categories,
        }

    def get_geographic_insights(self, top_n: int = 10) -> Dict[str, Any]:
        """Calculates geographic revenue and transaction distributions."""
        geo_col = self.mappings.get("geo_col")
        rev_col = self.mappings.get("revenue_col")
        trans_col = self.mappings.get("transaction_col")

        if not geo_col or geo_col not in self.df.columns:
            return {
                "available": False,
                "reason": "Geographic dimension (Country/Region/City) not detected in dataset.",
                "geography_breakdown": [],
            }

        total_revenue = float(self.df[rev_col].sum()) if rev_col else 1.0

        agg_dict = {}
        if rev_col:
            agg_dict["revenue"] = (rev_col, "sum")
        if trans_col:
            agg_dict["orders"] = (trans_col, "nunique")
        agg_dict["record_lines"] = (rev_col or geo_col, "size")

        # dropna=False keeps the Unknown (NULL country) member, so shares add up to the total
        geo_group = self.df.groupby(geo_col, as_index=False, dropna=False).agg(**agg_dict).sort_values(
            "revenue" if rev_col else "record_lines", ascending=False
        )

        results = []
        for _, row in geo_group.head(top_n).iterrows():
            rev = float(row.get("revenue", 0.0))
            ord_cnt = int(row.get("orders", row["record_lines"]))
            results.append({
                "region": str(row[geo_col]) if pd.notna(row[geo_col]) else "Unknown country",
                "revenue": round(rev, 2),
                "revenue_share_pct": round((rev / max(total_revenue, 1e-9)) * 100, 2),
                "transactions": ord_cnt,
                "average_basket_revenue": round(rev / max(ord_cnt, 1), 2),
            })

        return {
            "available": True,
            "geographic_column": geo_col,
            "total_distinct_regions": int(self.df[geo_col].nunique(dropna=True)),
            "unknown_region_lines": int(self.df[geo_col].isna().sum()),
            "geography_breakdown": results,
        }

    def get_temporal_seasonality(self) -> Dict[str, Any]:
        """Calculates Day of Week and Hour of Day retail shopping distributions."""
        date_col = self.mappings.get("date_col")
        rev_col = self.mappings.get("revenue_col")
        trans_col = self.mappings.get("transaction_col")

        if not date_col or date_col not in self.df.columns or self.df[date_col].isna().all():
            return {
                "available": False,
                "reason": "Timestamp column not available for seasonality analysis.",
                "day_of_week": [],
                "hour_of_day": [],
            }

        valid_df = self.df.dropna(subset=[date_col]).copy()
        total_rev = float(valid_df[rev_col].sum()) if rev_col else 1.0

        # Day of week
        valid_df["day_name"] = valid_df[date_col].dt.day_name()
        valid_df["day_idx"] = valid_df[date_col].dt.dayofweek  # 0=Monday, 6=Sunday

        dow_group = valid_df.groupby(["day_idx", "day_name"], as_index=False).agg(
            revenue=(rev_col, "sum") if rev_col else (date_col, "count"),
            orders=(trans_col, "nunique") if trans_col else (date_col, "count"),
        ).sort_values("day_idx")

        dow_records = []
        for _, row in dow_group.iterrows():
            rev = float(row["revenue"])
            ord_cnt = int(row["orders"])
            dow_records.append({
                "day_index": int(row["day_idx"]),
                "day_name": str(row["day_name"]),
                "revenue": round(rev, 2),
                "revenue_share_pct": round((rev / max(total_rev, 1e-9)) * 100, 2),
                "orders": ord_cnt,
                "average_order_value": round(rev / max(ord_cnt, 1), 2),
            })

        peak_day = max(dow_records, key=lambda x: x["revenue"]) if dow_records else None

        # Hour of day (only if time component is non-zero)
        has_time = (valid_df[date_col].dt.hour.nunique() > 1)
        hourly_records = []
        peak_hour = None

        if has_time:
            valid_df["hour"] = valid_df[date_col].dt.hour
            hour_group = valid_df.groupby("hour", as_index=False).agg(
                revenue=(rev_col, "sum") if rev_col else (date_col, "count"),
                orders=(trans_col, "nunique") if trans_col else (date_col, "count"),
            ).sort_values("hour")

            for _, row in hour_group.iterrows():
                rev = float(row["revenue"])
                ord_cnt = int(row["orders"])
                hourly_records.append({
                    "hour": int(row["hour"]),
                    "hour_label": f"{int(row['hour']):02d}:00",
                    "revenue": round(rev, 2),
                    "revenue_share_pct": round((rev / max(total_rev, 1e-9)) * 100, 2),
                    "orders": ord_cnt,
                })
            peak_hour = max(hourly_records, key=lambda x: x["revenue"]) if hourly_records else None

        return {
            "available": True,
            "peak_shopping_day": peak_day["day_name"] if peak_day else None,
            "peak_shopping_hour": peak_hour["hour_label"] if peak_hour else None,
            "day_of_week_distribution": dow_records,
            "hourly_distribution": hourly_records,
            "has_hourly_granularity": has_time,
        }

    def get_customer_spending_distribution(self) -> Dict[str, Any]:
        """Calculates customer spend, order frequency, and Pareto 80/20 distribution."""
        cust_col = self.mappings.get("customer_col")
        rev_col = self.mappings.get("revenue_col")
        trans_col = self.mappings.get("transaction_col")

        if not cust_col or cust_col not in self.df.columns:
            return {
                "available": False,
                "reason": "Dataset has no individual customer tracking identifiers (POS register data). Showing transaction basket distribution instead.",
                "basket_distribution": self._get_basket_distribution(),
            }

        valid_df = self.df.dropna(subset=[cust_col]).copy()
        # Filter guest placeholders if present
        non_guest = valid_df[~valid_df[cust_col].astype(str).str.startswith("GUEST_")]
        cust_target_df = non_guest if not non_guest.empty else valid_df

        if cust_target_df[cust_col].nunique() < 2:
            return {
                "available": False,
                "reason": "Dataset contains fewer than 2 distinct customers. Customer distribution requires multi-customer accounts.",
                "basket_distribution": self._get_basket_distribution(),
            }

        agg_dict = {}
        if rev_col:
            agg_dict["total_spend"] = (rev_col, "sum")
        if trans_col:
            agg_dict["order_count"] = (trans_col, "nunique")
        else:
            agg_dict["order_count"] = (cust_col, "count")

        cust_group = cust_target_df.groupby(cust_col, as_index=False).agg(**agg_dict)
        total_revenue = float(cust_group["total_spend"].sum()) if "total_spend" in cust_group else 1.0
        # Pareto shares are of customer-attributed revenue; lines with no customer id are reported, not hidden
        all_revenue = float(self.df[rev_col].sum()) if rev_col and rev_col in self.df.columns else None
        excluded_revenue = round(all_revenue - total_revenue, 2) if all_revenue is not None and "total_spend" in cust_group else None
        n_cust = len(cust_group)

        # Spend statistics
        spend_series = cust_group["total_spend"] if "total_spend" in cust_group else pd.Series([0.0])
        q25 = float(spend_series.quantile(0.25))
        q50 = float(spend_series.quantile(0.50))
        q75 = float(spend_series.quantile(0.75))

        spend_stats = {
            "mean_spend": round(float(spend_series.mean()), 2),
            "median_spend": round(q50, 2),
            "std_spend": round(float(spend_series.std()), 2) if n_cust > 1 else 0.0,
            "min_spend": round(float(spend_series.min()), 2),
            "max_spend": round(float(spend_series.max()), 2),
            "q25_spend": round(q25, 2),
            "q75_spend": round(q75, 2),
        }

        # Order frequency distribution
        freq_series = cust_group["order_count"]
        frequency_bins = {
            "1_order": int((freq_series == 1).sum()),
            "2_to_5_orders": int(((freq_series >= 2) & (freq_series <= 5)).sum()),
            "6_to_10_orders": int(((freq_series >= 6) & (freq_series <= 10)).sum()),
            "more_than_10_orders": int((freq_series > 10).sum()),
        }

        # Pareto 80/20 analysis
        sorted_cust = cust_group.sort_values("total_spend", ascending=False).reset_index(drop=True)
        top_20_count = max(int(np.ceil(0.20 * n_cust)), 1)
        top_20_spend = float(sorted_cust.head(top_20_count)["total_spend"].sum())
        pareto_share_pct = round((top_20_spend / max(total_revenue, 1e-9)) * 100, 2)

        # Top 10 highest value customers
        top_customers = []
        for _, row in sorted_cust.head(10).iterrows():
            c_spend = float(row["total_spend"])
            top_customers.append({
                "customer_id": str(row[cust_col]),
                "total_spend": round(c_spend, 2),
                "orders": int(row["order_count"]),
                "spend_share_pct": round((c_spend / max(total_revenue, 1e-9)) * 100, 2),
            })

        return {
            "available": True,
            "customer_column": cust_col,
            "total_customers_analyzed": n_cust,
            "spend_summary": spend_stats,
            "frequency_distribution": frequency_bins,
            "pareto_analysis": {
                "top_20_pct_customer_count": top_20_count,
                "revenue_generated_by_top_20_pct": round(top_20_spend, 2),
                "revenue_share_by_top_20_pct": pareto_share_pct,
                "follows_pareto_principle": pareto_share_pct >= 75.0,
                "revenue_basis": "customer_attributed",
                "analyzed_revenue": round(total_revenue, 2),
                "excluded_untracked_revenue": excluded_revenue,
                "excluded_untracked_lines": int(len(self.df) - len(cust_target_df)),
            },
            "top_10_customers": top_customers,
        }

    def _get_basket_distribution(self) -> Dict[str, Any]:
        """Calculates transaction basket size and value distribution for datasets without customer IDs."""
        trans_col = self.mappings.get("transaction_col")
        rev_col = self.mappings.get("revenue_col")
        qty_col = self.mappings.get("quantity_col")

        group_col = trans_col if (trans_col and trans_col in self.df.columns) else None
        if not group_col:
            return {"available": False, "reason": "No transaction ID to group baskets."}

        basket = self.df.groupby(group_col).agg(
            basket_revenue=(rev_col, "sum") if rev_col else (group_col, "count"),
            basket_units=(qty_col, "sum") if qty_col else (group_col, "count"),
            item_count=(group_col, "count"),
        )

        return {
            "available": True,
            "total_baskets": len(basket),
            "mean_basket_revenue": round(float(basket["basket_revenue"].mean()), 2),
            "median_basket_revenue": round(float(basket["basket_revenue"].median()), 2),
            "mean_basket_units": round(float(basket["basket_units"].mean()), 2),
            "mean_items_per_basket": round(float(basket["item_count"].mean()), 2),
        }

    def get_numerical_statistics(self) -> Dict[str, Any]:
        """Computes academic summary statistics for all continuous numeric columns."""
        numeric_cols = self.df.select_dtypes(include=[np.number]).columns
        stats_dict = {}

        for col in numeric_cols:
            series = self.df[col].dropna()
            if series.empty:
                continue

            n = len(series)
            mean_val = float(series.mean())
            std_val = float(series.std()) if n > 1 else 0.0
            q25 = float(series.quantile(0.25))
            median_val = float(series.median())
            q75 = float(series.quantile(0.75))
            iqr = q75 - q25

            # Skewness and kurtosis
            skew_val = float(series.skew()) if n > 2 else 0.0
            kurt_val = float(series.kurtosis()) if n > 3 else 0.0

            stats_dict[col] = {
                "count": n,
                "mean": round(mean_val, 4),
                "std": round(std_val, 4),
                "min": round(float(series.min()), 4),
                "q25": round(q25, 4),
                "median": round(median_val, 4),
                "q75": round(q75, 4),
                "max": round(float(series.max()), 4),
                "iqr": round(iqr, 4),
                "skewness": round(skew_val, 4),
                "kurtosis": round(kurt_val, 4),
                "distribution_shape": "heavily_right_skewed" if skew_val > 1.0 else ("symmetric" if abs(skew_val) < 0.5 else "moderately_skewed"),
            }

        return stats_dict

    def get_cancellation_analysis(self) -> Dict[str, Any]:
        """Calculates return and cancellation impact if recorded."""
        status_col = self.mappings.get("status_col")
        trans_col = self.mappings.get("transaction_col")
        rev_col = self.mappings.get("revenue_col")

        # Check for status column or leading 'C' in transaction IDs
        has_cancellations = False
        cancelled_rows = 0
        total_rows = len(self.df)

        if status_col and status_col in self.df.columns:
            has_cancellations = True
            cancelled_rows = int(self.df[status_col].astype(str).str.lower().isin(["cancelled", "cancellation", "true", "1"]).sum())
        elif trans_col and trans_col in self.df.columns:
            c_mask = self.df[trans_col].astype(str).str.upper().str.startswith("C")
            cancelled_rows = int(c_mask.sum())
            if cancelled_rows > 0:
                has_cancellations = True

        if not has_cancellations or cancelled_rows == 0:
            return {
                "available": True,
                "cancellations_detected": False,
                "cancelled_records_count": 0,
                "cancellation_rate_pct": 0.0,
                "note": "No cancellation lines in this dataset.",
            }

        rate = round((cancelled_rows / max(total_rows, 1)) * 100, 2)
        return {
            "available": True,
            "cancellations_detected": True,
            "cancelled_records_count": cancelled_rows,
            "cancellation_rate_pct": rate,
            "note": f"{cancelled_rows} cancellation records ({rate}%) identified in source transactions.",
        }

    def generate_full_eda_report(self, dataset_name: str = "Active Dataset") -> Dict[str, Any]:
        """Generates comprehensive EDA report encompassing all analytical dimensions."""
        return {
            "dataset_name": dataset_name,
            "overview_kpis": self.get_overview_kpis(),
            "revenue_trends": self.get_revenue_trends(),
            "top_products_and_categories": self.get_top_products_and_categories(),
            "geographic_insights": self.get_geographic_insights(),
            "temporal_seasonality": self.get_temporal_seasonality(),
            "customer_distribution": self.get_customer_spending_distribution(),
            "continuous_variable_statistics": self.get_numerical_statistics(),
            "cancellation_analysis": self.get_cancellation_analysis(),
        }
