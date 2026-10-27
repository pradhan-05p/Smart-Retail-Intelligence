"""
Market Basket Analysis Engine using Apriori Algorithm.
Mines frequent itemsets and association rules (Support, Confidence, Lift)
across arbitrary retail transaction and POS datasets.
"""

from typing import Dict, List, Optional, Any, Tuple
import pandas as pd
import numpy as np

from mlxtend.preprocessing import TransactionEncoder
from mlxtend.frequent_patterns import apriori, association_rules

from src.analytics.dataset_resolver import DatasetResolver

# Service codes and non-merchandise tokens to exclude in retail e-commerce
NON_MERCHANDISE_CODES = {
    "POST", "D", "M", "BANK CHARGES", "AMAZON FEE", "MANUAL",
    "CRUK", "PADS", "DOT", "S", "ADJUST", "ADJUST2"
}


class MarketBasketEngine:
    """Performs association rule mining using Apriori algorithm."""

    def __init__(self, df: pd.DataFrame, mappings: Optional[Dict[str, Optional[str]]] = None):
        self.df = df.copy()
        self.mappings = mappings or DatasetResolver.discover_column_roles(self.df)

    def check_suitability(self) -> Dict[str, Any]:
        """Checks if dataset satisfies requirements for Market Basket Mining across any structure."""
        baskets, total_orders = self._prepare_transactions(sample_size=100)
        
        if len(baskets) >= 2:
            unique_items = set()
            for b in baskets:
                unique_items.update(b)
            return {
                "is_supported": True,
                "status": "SUPPORTED",
                "transaction_column": self.mappings.get("transaction_col") or "Transaction / Basket",
                "product_column": self.mappings.get("product_col") or "Item",
                "total_transactions": total_orders,
                "total_unique_items": len(unique_items),
            }

        trans_col = self.mappings.get("transaction_col")
        prod_col = self.mappings.get("product_col")

        missing = []
        if not trans_col or trans_col not in self.df.columns:
            missing.append("transaction_identifier")
        if not prod_col or prod_col not in self.df.columns:
            missing.append("product_identifier")

        if missing:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": f"Market Basket Analysis requires transaction IDs and product items. Missing: {', '.join(missing)}.",
                "missing_fields": missing,
                "recommendation": "Provide a transaction dataset with an order/invoice ID and item description or product SKU.",
            }

        return {
            "is_supported": False,
            "status": "NOT_SUPPORTED",
            "reason": f"Insufficient multi-item transactions found (found {len(baskets)} multi-item baskets) to mine association rules.",
            "missing_fields": ["sufficient_multi_item_transactions"],
            "recommendation": "Provide a dataset containing multiple transactions with 2 or more co-purchased items.",
        }

    def _prepare_transactions(self, sample_size: Optional[int] = None) -> Tuple[List[List[str]], int]:
        """Extracts cleaned transaction itemsets across all supported formats."""
        import re
        trans_col = self.mappings.get("transaction_col")
        prod_col = self.mappings.get("description_col") or self.mappings.get("product_col")

        # Format 1: Standard vertical format (trans_id, prod_name)
        if trans_col and prod_col and trans_col in self.df.columns and prod_col in self.df.columns:
            clean_df = self.df.dropna(subset=[trans_col, prod_col]).copy()
            # Cancellations / returns are not purchases (ingestion cleaning is optional, so drop them here)
            qty_col = self.mappings.get("quantity_col")
            if qty_col and qty_col in clean_df.columns:
                clean_df = clean_df[pd.to_numeric(clean_df[qty_col], errors="coerce") > 0]
            clean_df = clean_df[~clean_df[trans_col].astype(str).str.strip().str.upper().str.startswith("C")]
            clean_df = clean_df[
                ~clean_df[prod_col].astype(str).str.strip().str.upper().isin(NON_MERCHANDISE_CODES)
            ]
            clean_df = clean_df[clean_df[prod_col].astype(str).str.strip().str.len() > 1]
            grouped = clean_df.groupby(trans_col)[prod_col].apply(
                lambda items: sorted(list(set(str(item).strip() for item in items if str(item).strip())))
            )
            multi_item_baskets = [basket for basket in grouped if len(basket) >= 2]
            total_orders = len(grouped)
            if multi_item_baskets:
                if sample_size and len(multi_item_baskets) > sample_size:
                    np.random.seed(42)
                    idx = np.random.choice(len(multi_item_baskets), size=sample_size, replace=False)
                    multi_item_baskets = [multi_item_baskets[i] for i in idx]
                return multi_item_baskets, total_orders
            # Mapped transaction + product columns are authoritative: single-item invoices mean no
            # baskets, never baskets invented by splitting description text in the formats below.
            return [], total_orders

        # Format 2: Delimited items column (e.g. "milk, bread, butter")
        for col in self.df.columns:
            sample = self.df[col].dropna().astype(str).head(10)
            if sample.str.contains(r"[,;|]").mean() >= 0.4:
                baskets = []
                for val in self.df[col].dropna():
                    items = [x.strip() for x in re.split(r"[,;|]", str(val)) if x.strip() and x.strip().upper() not in NON_MERCHANDISE_CODES and len(x.strip()) > 1]
                    if len(items) >= 2:
                        baskets.append(sorted(list(set(items))))
                if len(baskets) >= 2:
                    total_orders = len(self.df[col].dropna())
                    if sample_size and len(baskets) > sample_size:
                        np.random.seed(42)
                        idx = np.random.choice(len(baskets), size=sample_size, replace=False)
                        baskets = [baskets[i] for i in idx]
                    return baskets, total_orders

        # Format 3: Horizontal item columns (each row contains items across multiple columns)
        non_retail = {"salary", "department", "employee", "student", "grade", "firstname", "lastname", "email", "phone"}
        cols_lower = [str(c).lower().replace("_", "").replace(" ", "") for c in self.df.columns]
        has_non_retail = any(any(nr in c for nr in non_retail) for c in cols_lower)
        has_item_header = any(any(k in c for k in ["item", "product", "sku", "goods", "article"]) for c in cols_lower)

        if len(self.df.columns) >= 2 and not has_non_retail and has_item_header:
            baskets = []
            for _, row in self.df.iterrows():
                items = [
                    str(x).strip() for x in row.dropna()
                    if str(x).strip() and str(x).strip().upper() not in NON_MERCHANDISE_CODES
                    and len(str(x).strip()) > 1
                    and not str(x).strip().replace(".", "").replace("-", "").isdigit()
                ]
                if len(items) >= 2:
                    baskets.append(sorted(list(set(items))))
            if len(baskets) >= 2:
                total_orders = len(self.df)
                if sample_size and len(baskets) > sample_size:
                    np.random.seed(42)
                    idx = np.random.choice(len(baskets), size=sample_size, replace=False)
                    baskets = [baskets[i] for i in idx]
                return baskets, total_orders

        # Format 4: One-hot / Boolean item matrix
        cols_binary = [c for c in self.df.columns if set(self.df[c].dropna().unique()).issubset({0, 1, True, False, "0", "1", "True", "False", "true", "false"})]
        if len(cols_binary) >= 3 and len(cols_binary) == len(self.df.columns):
            baskets = []
            for _, row in self.df.iterrows():
                items = [str(c).strip() for c in cols_binary if row[c] in (1, True, "1", "True", "true")]
                if len(items) >= 2:
                    baskets.append(sorted(items))
            if len(baskets) >= 2:
                total_orders = len(self.df)
                if sample_size and len(baskets) > sample_size:
                    np.random.seed(42)
                    idx = np.random.choice(len(baskets), size=sample_size, replace=False)
                    baskets = [baskets[i] for i in idx]
                return baskets, total_orders

        return [], 0

    def mine_rules(
        self,
        min_support: float = 0.02,
        min_confidence: float = 0.30,
        min_lift: float = 1.0,
        max_len: int = 3,
        sample_size: Optional[int] = 15000,
        max_rules: Optional[int] = 50,
    ) -> Dict[str, Any]:
        """
        Executes Apriori association rule mining with exactly the requested thresholds.

        Args:
            min_support: Minimum itemset support threshold (e.g. 0.02 = 2%)
            min_confidence: Minimum rule confidence threshold (e.g. 0.30 = 30%)
            min_lift: Minimum lift threshold (e.g. 1.0 for positive affinity)
            max_len: Maximum itemset length (default: 3)
            sample_size: Sample transactions cap for ultra-fast response on massive benchmarks
            max_rules: Cap on the returned rules list (None = all); the discovered count is never capped

        Returns:
            Structured frequent itemsets, association rules, and cross-sell metrics.
        """
        suitability = self.check_suitability()
        if not suitability["is_supported"]:
            return suitability

        baskets, total_orders = self._prepare_transactions(sample_size=sample_size)
        n_baskets = len(baskets)

        if n_baskets < 2:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": "Fewer than 2 multi-item transactions were found. Cannot mine cross-sell associations.",
                "total_orders_examined": total_orders,
                "multi_item_baskets_found": n_baskets,
            }

        # 1. Encode transactions into one-hot boolean matrix
        te = TransactionEncoder()
        te_ary = te.fit(baskets).transform(baskets)
        df_encoded = pd.DataFrame(te_ary, columns=te.columns_)

        # Mine frequent itemsets strictly obeying requested min_support
        effective_support = float(min_support)
        try:
            frequent_itemsets = apriori(
                df_encoded,
                min_support=effective_support,
                use_colnames=True,
                max_len=max_len,
            )
        except Exception:
            frequent_itemsets = pd.DataFrame()

        # Thresholds are never lowered (DECISION.md); kept in metadata for the documented contract
        threshold_adjusted = False

        if frequent_itemsets.empty:
            return {
                "is_supported": True,
                "status": "NO_RULES_FOUND",
                "message": (
                    f"No frequent itemsets satisfied minimum support of {min_support:.4f}. "
                    "Try lowering min_support."
                ),
                "metadata": {
                    "algorithm": "Apriori",
                    "total_transactions_analyzed": n_baskets,
                    "total_orders_in_dataset": total_orders,
                    "sample_applied": (sample_size is not None and sample_size < total_orders),
                    "distinct_products": len(te.columns_),
                    "requested_min_support": min_support,
                    "effective_min_support": effective_support,
                    "requested_min_confidence": min_confidence,
                    "effective_min_confidence": min_confidence,
                    "threshold_adjusted": threshold_adjusted,
                    "frequent_itemsets_found": 0,
                    "association_rules_discovered": 0,
                },
                "baskets_analyzed": n_baskets,
                "rules": [],
                "top_bundles": [],
            }

        # Add itemset length column
        frequent_itemsets["length"] = frequent_itemsets["itemsets"].apply(lambda x: len(x))

        # 2. Generate association rules strictly obeying requested min_confidence
        effective_confidence = float(min_confidence)
        try:
            rules_df = association_rules(
                frequent_itemsets,
                metric="confidence",
                min_threshold=effective_confidence,
            )
        except Exception:
            rules_df = pd.DataFrame()

        # Filter by min_lift
        if not rules_df.empty and "lift" in rules_df.columns:
            rules_df = rules_df[
                (rules_df["confidence"] >= effective_confidence) &
                (rules_df["lift"] >= min_lift)
            ]
            rules_df = rules_df.sort_values("lift", ascending=False)

        # 3. Format structured rules list
        rules_list = []
        max_lift = 0.0

        if not rules_df.empty:
            shown = rules_df if max_rules is None else rules_df.head(max_rules)
            for _, row in shown.iterrows():
                antecedents = list(row["antecedents"])
                consequents = list(row["consequents"])
                supp = float(row["support"])
                conf = float(row["confidence"])
                lift_val = float(row["lift"])
                max_lift = max(max_lift, lift_val)

                rules_list.append({
                    "antecedents": antecedents,
                    "consequents": consequents,
                    "antecedent_str": " + ".join(antecedents),
                    "consequent_str": " + ".join(consequents),
                    "support": round(supp, 4),
                    "support_pct": round(supp * 100, 2),
                    "confidence": round(conf, 4),
                    "confidence_pct": round(conf * 100, 2),
                    "lift": round(lift_val, 2),
                    "affinity_strength": (
                        "Extremely High" if lift_val >= 10.0 else
                        ("High" if lift_val >= 3.0 else "Moderate")
                    ),
                })

        # 4. Top multi-item frequent bundles (size >= 2)
        bundles = []
        multi_itemsets = frequent_itemsets[frequent_itemsets["length"] >= 2].sort_values("support", ascending=False)
        for _, row in multi_itemsets.head(20).iterrows():
            items = list(row["itemsets"])
            b_supp = float(row["support"])
            bundles.append({
                "items": items,
                "bundle_size": len(items),
                "support": round(b_supp, 4),
                "support_pct": round(b_supp * 100, 2),
                "basket_count": int(round(b_supp * n_baskets)),
            })

        return {
            "is_supported": True,
            "status": "SUCCESS",
            "metadata": {
                "algorithm": "Apriori",
                "total_transactions_analyzed": n_baskets,
                "total_orders_in_dataset": total_orders,
                "sample_applied": (sample_size is not None and sample_size < total_orders),
                "distinct_products": len(te.columns_),
                "requested_min_support": min_support,
                "effective_min_support": round(effective_support, 4),
                "requested_min_confidence": min_confidence,
                "effective_min_confidence": round(effective_confidence, 2),
                "threshold_adjusted": threshold_adjusted,
                "min_lift": min_lift,
                "frequent_itemsets_found": len(frequent_itemsets),
                "association_rules_discovered": int(len(rules_df)),
                "rules_returned": len(rules_list),
                "max_lift_achieved": round(float(rules_df["lift"].max()), 2) if not rules_df.empty else 0.0,
            },
            "rules": rules_list,
            "top_bundles": bundles,
        }

    def get_product_recommendations(
        self,
        product_query: str,
        top_n: int = 5,
        min_support: float = 0.02,
        min_confidence: float = 0.30,
        min_lift: float = 1.0,
    ) -> Dict[str, Any]:
        """Returns companion products from every rule that meets the caller's thresholds."""
        thresholds = {"min_support": min_support, "min_confidence": min_confidence, "min_lift": min_lift}
        mining_res = self.mine_rules(max_rules=None, **thresholds)
        if not mining_res.get("is_supported") or not mining_res.get("rules"):
            return {
                "product_query": product_query,
                "thresholds": thresholds,
                "recommendations_found": 0,
                "recommendations": [],
                "message": mining_res.get("reason") or "No association rules meet these thresholds for this dataset.",
            }

        q = product_query.strip().lower()
        matched_rules = []

        for rule in mining_res["rules"]:
            # Check if query matches any item in antecedents
            if any(q in str(ant).lower() for ant in rule["antecedents"]):
                for cons in rule["consequents"]:
                    matched_rules.append({
                        "recommended_product": cons,
                        "confidence_pct": rule["confidence_pct"],
                        "lift": rule["lift"],
                        "support_pct": rule["support_pct"],
                        "trigger_product": rule["antecedent_str"],
                    })

        # Deduplicate recommendations keeping highest lift
        deduped = {}
        for r in matched_rules:
            item = r["recommended_product"]
            if item not in deduped or r["lift"] > deduped[item]["lift"]:
                deduped[item] = r

        results = sorted(list(deduped.values()), key=lambda x: x["lift"], reverse=True)[:top_n]

        out = {
            "product_query": product_query,
            "thresholds": thresholds,
            "rules_searched": len(mining_res["rules"]),
            "recommendations_found": len(results),
            "recommendations": results,
        }
        if not results:
            out["message"] = f"No rule meeting these thresholds has '{product_query}' as a trigger product."
        return out
