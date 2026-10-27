"""
Customer RFM (Recency, Frequency, Monetary) Segmentation Engine.
Computes log-transformed, StandardScaler-normalized K-Means clustering (k=4)
with academic reproducibility and transparent feasibility guardrails for arbitrary datasets.
"""

from typing import Dict, Optional, Any
import pandas as pd
import numpy as np
from sklearn.preprocessing import StandardScaler
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score

from src.analytics.dataset_resolver import DatasetResolver

# DECISION.md: any account with recency > 180 days must be At Risk / Hibernating
RECENCY_GUARDRAIL_DAYS = 180


class RFMEngine:
    """Performs customer RFM segmentation using unsupervised K-Means clustering."""

    def __init__(self, df: pd.DataFrame, mappings: Optional[Dict[str, Optional[str]]] = None):
        self.df = df.copy()
        self.mappings = mappings or DatasetResolver.discover_column_roles(self.df)
        self._prepare_data()

    def _prepare_data(self):
        """Prepares datatypes for RFM analysis."""
        date_col = self.mappings.get("date_col")
        if date_col and date_col in self.df.columns:
            if not pd.api.types.is_datetime64_any_dtype(self.df[date_col]):
                self.df[date_col] = pd.to_datetime(self.df[date_col], errors="coerce")

        rev_col = self.mappings.get("revenue_col")
        if rev_col and rev_col in self.df.columns:
            self.df[rev_col] = pd.to_numeric(self.df[rev_col], errors="coerce").fillna(0.0)

    def check_suitability(self) -> Dict[str, Any]:
        """Verifies if dataset satisfies prerequisites for customer RFM segmentation."""
        cust_col = self.mappings.get("customer_col")
        date_col = self.mappings.get("date_col")
        rev_col = self.mappings.get("revenue_col")

        missing = []
        if not cust_col or cust_col not in self.df.columns:
            missing.append("customer_identifier")
        if not date_col or date_col not in self.df.columns:
            missing.append("timestamp")
        if not rev_col or rev_col not in self.df.columns:
            missing.append("monetary_measure")

        if missing:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": f"Dataset is missing required dimensions for RFM segmentation: {', '.join(missing)}.",
                "missing_fields": missing,
                "recommendation": "Upload a dataset containing unique customer IDs, purchase timestamps, and transaction amounts (e.g. e-commerce transactions).",
            }

        valid_cust = self.df.dropna(subset=[cust_col, date_col, rev_col])
        # Filter GUEST placeholders
        non_guest = valid_cust[~valid_cust[cust_col].astype(str).str.startswith("GUEST_")]
        n_unique_cust = int(non_guest[cust_col].nunique())

        if n_unique_cust < 5:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": f"Dataset contains only {n_unique_cust} distinct non-guest customers (minimum 5 required for k=4 clustering).",
                "missing_fields": ["sufficient_customer_population"],
                "recommendation": "Customer segmentation requires a minimum sample of tracked customer accounts.",
            }

        return {
            "is_supported": True,
            "status": "SUPPORTED",
            "customer_column": cust_col,
            "date_column": date_col,
            "revenue_column": rev_col,
            "unique_customers": n_unique_cust,
        }

    def compute_rfm_table(self) -> pd.DataFrame:
        """Calculates raw Recency, Frequency, and Monetary metrics for each customer."""
        cust_col = self.mappings["customer_col"]
        date_col = self.mappings["date_col"]
        rev_col = self.mappings["revenue_col"]
        trans_col = self.mappings.get("transaction_col")

        valid_df = self.df.dropna(subset=[cust_col, date_col, rev_col]).copy()
        # Exclude GUEST placeholders if real customers exist
        non_guest = valid_df[~valid_df[cust_col].astype(str).str.startswith("GUEST_")]
        clean_df = non_guest if not non_guest.empty else valid_df

        # Reference date is max date + 1 day
        ref_date = clean_df[date_col].max() + pd.Timedelta(days=1)

        # Recency and frequency count purchases only: cancellations/returns (revenue <= 0) are not visits.
        # Monetary stays net spend (purchases minus returns).
        purchases = clean_df[clean_df[rev_col] > 0]
        agg_kwargs = {"recency": (date_col, lambda dates: int((ref_date - dates.max()).days))}
        if trans_col and trans_col in purchases.columns:
            agg_kwargs["frequency"] = (trans_col, "nunique")
        else:
            agg_kwargs["frequency"] = (cust_col, "count")

        rfm = purchases.groupby(cust_col, as_index=False).agg(**agg_kwargs)
        net_spend = clean_df.groupby(cust_col)[rev_col].sum()
        rfm["monetary"] = rfm[cust_col].map(net_spend)
        self.excluded_no_purchase_customers = int(clean_df[cust_col].nunique() - len(rfm))
        # Ensure values are strictly non-negative
        rfm["monetary"] = rfm["monetary"].clip(lower=0.01)
        rfm["recency"] = rfm["recency"].clip(lower=1)
        rfm["frequency"] = rfm["frequency"].clip(lower=1)

        return rfm

    def run_rfm_clustering(self, k: int = 4, random_state: int = 42) -> Dict[str, Any]:
        """
        Executes end-to-end K-Means customer segmentation on log-scaled, standardized RFM metrics.
        
        Args:
            k: Number of clusters (default: 4 per DMDW benchmark)
            random_state: Deterministic random seed for reproducibility
            
        Returns:
            Structured cluster profiles, segment assignments, and evaluation metrics.
        """
        suitability = self.check_suitability()
        if not suitability["is_supported"]:
            return suitability

        rfm = self.compute_rfm_table()
        cust_col = self.mappings["customer_col"]
        if len(rfm) < max(k + 1, 5):
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": f"Only {len(rfm)} customers have at least one purchase (revenue > 0); k={k} clustering needs at least {max(k + 1, 5)}.",
                "missing_fields": ["sufficient_customer_population"],
                "excluded_no_purchase_customers": self.excluded_no_purchase_customers,
            }

        # 1. Log transform skewed features
        rfm_log = pd.DataFrame()
        rfm_log["recency_log"] = np.log1p(rfm["recency"])
        rfm_log["frequency_log"] = np.log1p(rfm["frequency"])
        rfm_log["monetary_log"] = np.log1p(rfm["monetary"])

        # 2. Standardize features
        scaler = StandardScaler()
        scaled_features = scaler.fit_transform(rfm_log)

        # 3. Fit K-Means
        kmeans = KMeans(n_clusters=k, random_state=random_state, n_init=10)
        clusters = kmeans.fit_predict(scaled_features)
        rfm["cluster"] = clusters

        # 4. Calculate silhouette score (using sample if large dataset for rapid response)
        n_samples = len(scaled_features)
        if n_samples > 10000:
            sample_idx = np.random.RandomState(random_state).choice(n_samples, size=5000, replace=False)
            sil_score = round(float(silhouette_score(scaled_features[sample_idx], clusters[sample_idx])), 4)
        elif n_samples >= k + 1:
            sil_score = round(float(silhouette_score(scaled_features, clusters)), 4)
        else:
            sil_score = 0.0

        # 5. Cluster profiling and segment labeling
        cluster_summary = rfm.groupby("cluster").agg(
            customer_count=(cust_col, "count"),
            mean_recency=("recency", "mean"),
            median_recency=("recency", "median"),
            mean_frequency=("frequency", "mean"),
            median_frequency=("frequency", "median"),
            mean_monetary=("monetary", "mean"),
            total_monetary=("monetary", "sum"),
        ).reset_index()

        total_customers = len(rfm)
        total_revenue = float(rfm["monetary"].sum())

        segment_archetypes = {
            "champions": {
                "name": "Champions",
                "description": "High-value, highly active buyers with recent transactions and substantial basket spend.",
                "strategy": "Reward with VIP perks, exclusive previews, and loyalty tiers.",
            },
            "loyal": {
                "name": "Loyal Customers",
                "description": "Regular buyers with moderate-to-high frequency and steady spending patterns.",
                "strategy": "Upsell higher-margin products and incentivize higher basket frequency.",
            },
            "at_risk": {
                "name": "At Risk",
                "description": "Previously frequent or high-spending accounts that have not purchased recently.",
                "strategy": "Re-engage with targeted win-back campaigns and personalized incentives.",
            },
            "hibernating": {
                "name": "Hibernating / Inactive",
                "description": "Long-inactive accounts with low order count and minimal lifetime spend.",
                "strategy": "Low-cost automated re-activation campaigns or budget reallocation.",
            },
        }

        # Deterministically order clusters by recency and monetary/frequency value
        sorted_by_recency = cluster_summary.sort_values("median_recency", ascending=True)["cluster"].tolist()

        def fm_score(cid):
            c_row = cluster_summary[cluster_summary["cluster"] == cid].iloc[0]
            m_norm = c_row["mean_monetary"] / max(cluster_summary["mean_monetary"].max(), 1.0)
            f_norm = c_row["mean_frequency"] / max(cluster_summary["mean_frequency"].max(), 1.0)
            return m_norm + f_norm

        half = max(len(sorted_by_recency) // 2, 1)
        active_cids = sorted_by_recency[:half]
        lapsed_cids = sorted_by_recency[half:]

        active_cids.sort(key=fm_score, reverse=True)
        lapsed_cids.sort(key=fm_score, reverse=True)

        ordered_archetypes = [
            segment_archetypes["champions"],
            segment_archetypes["loyal"],
            segment_archetypes["at_risk"],
            segment_archetypes["hibernating"],
        ]

        assigned_order = active_cids + lapsed_cids
        segment_mapping = {}
        for idx, cid in enumerate(assigned_order):
            segment_mapping[cid] = ordered_archetypes[idx % len(ordered_archetypes)]

        # Recency guardrail (DECISION.md): ANY account with recency > 180 days is At Risk or Hibernating,
        # whatever its cluster. Lapsed buyers with historical spending (e.g. Customer 12346 with
        # recency 326d) are therefore At Risk, never Champions or Loyal Customers.
        lapsed_names = (segment_archetypes["at_risk"]["name"], segment_archetypes["hibernating"]["name"])

        def _get_customer_segment(row):
            base_name = segment_mapping[row["cluster"]]["name"]
            if row["recency"] > RECENCY_GUARDRAIL_DAYS and base_name not in lapsed_names:
                return segment_archetypes["at_risk"]["name"]
            return base_name

        rfm["segment_name"] = rfm.apply(_get_customer_segment, axis=1)
        guardrail_reassigned = int((rfm["segment_name"] != rfm["cluster"].map(lambda c: segment_mapping[c]["name"])).sum())

        # Segment cards are built from the final per-customer labels, so they agree with the assignments
        archetype_by_name = {a["name"]: a for a in segment_archetypes.values()}
        segment_summary = rfm.groupby("segment_name").agg(
            customer_count=(cust_col, "count"),
            mean_recency=("recency", "mean"),
            median_recency=("recency", "median"),
            mean_frequency=("frequency", "mean"),
            median_frequency=("frequency", "median"),
            mean_monetary=("monetary", "mean"),
            total_monetary=("monetary", "sum"),
            cluster_ids=("cluster", lambda s: sorted(int(c) for c in s.unique())),
        ).reset_index()

        segments_output = []
        for _, row in segment_summary.iterrows():
            arch = archetype_by_name[row["segment_name"]]
            c_count = int(row["customer_count"])
            c_rev = float(row["total_monetary"])

            segments_output.append({
                "cluster_ids": row["cluster_ids"],
                "segment_name": arch["name"],
                "description": arch["description"],
                "strategy": arch["strategy"],
                "customer_count": c_count,
                "customer_share_pct": round((c_count / max(total_customers, 1)) * 100, 2),
                "total_revenue": round(c_rev, 2),
                "revenue_share_pct": round((c_rev / max(total_revenue, 1e-9)) * 100, 2),
                "mean_recency_days": round(float(row["mean_recency"]), 1),
                "median_recency_days": round(float(row["median_recency"]), 1),
                "mean_frequency_orders": round(float(row["mean_frequency"]), 2),
                "median_frequency_orders": round(float(row["median_frequency"]), 1),
                "mean_monetary_spend": round(float(row["mean_monetary"]), 2),
            })

        # Sort output by revenue descending
        segments_output.sort(key=lambda s: s["total_revenue"], reverse=True)

        # Preview customer assignments (top 20)
        sample_assignments = []
        for _, row in rfm.head(20).iterrows():
            sample_assignments.append({
                "customer_id": str(row[cust_col]),
                "recency": int(row["recency"]),
                "frequency": int(row["frequency"]),
                "monetary": round(float(row["monetary"]), 2),
                "cluster": int(row["cluster"]),
                "segment_name": str(row["segment_name"]),
            })

        return {
            "is_supported": True,
            "status": "SUCCESS",
            "model_metadata": {
                "algorithm": "K-Means",
                "k_clusters": k,
                "random_state": random_state,
                "feature_scaling": "StandardScaler",
                "log_transformed": True,
                "inertia": round(float(kmeans.inertia_), 2),
                "silhouette_score": sil_score,
                "total_customers_clustered": total_customers,
                "total_revenue_clustered": round(total_revenue, 2),
                "feature_definitions": {
                    "recency": "Days from the customer's last purchase (revenue > 0) to the day after the dataset's last date.",
                    "frequency": "Distinct invoices with revenue > 0 (purchase lines when no invoice column is mapped).",
                    "monetary": "Net spend: sum of line revenue including returns, floored at 0.01 before log scaling.",
                },
                "eligibility": {
                    "customers_with_lines": int(suitability["unique_customers"]),
                    "excluded_no_purchase_customers": self.excluded_no_purchase_customers,
                    "excluded_reason": "Customers whose only lines are cancellations/returns (revenue <= 0) have no purchase to date.",
                    "excluded_untracked_lines": int(self.df[cust_col].isna().sum()),
                    "untracked_reason": "Lines without a customer id belong to no customer and are not clustered.",
                },
                "recency_guardrail": {
                    "threshold_days": RECENCY_GUARDRAIL_DAYS,
                    "rule": "Any customer with recency above the threshold is labelled At Risk unless already At Risk or Hibernating.",
                    "customers_reassigned": guardrail_reassigned,
                },
            },
            "segments": segments_output,
            "sample_customer_assignments": sample_assignments,
        }
