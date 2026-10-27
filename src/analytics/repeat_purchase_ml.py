"""
Repeat Purchase Machine Learning Engine.
Predicts whether a customer will return to make a purchase in the subsequent 30-day window.
Implements temporal train-test splitting (zero lookahead leakage), feature engineering,
and benchmarks Baseline vs. Logistic Regression vs. Random Forest.
"""

from typing import Dict, Optional, Any, Tuple
import pandas as pd
import numpy as np
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
    confusion_matrix,
)

from src.analytics.dataset_resolver import DatasetResolver


class InsufficientHistory(ValueError):
    """The data cannot fill the observation and prediction windows."""


def _auc(y_true, scores) -> Optional[float]:
    """ROC-AUC, or None when the test split holds one class (AUC is undefined, not 0.5)."""
    return round(float(roc_auc_score(y_true, scores)), 4) if len(np.unique(y_true)) > 1 else None


class RepeatPurchaseML:
    """Predicts customer repeat purchases using temporal observation-prediction windows."""

    def __init__(self, df: pd.DataFrame, mappings: Optional[Dict[str, Optional[str]]] = None):
        self.df = df.copy()
        self.mappings = mappings or DatasetResolver.discover_column_roles(self.df)
        self._prepare_data()

    def _prepare_data(self):
        """Standardizes temporal and numerical datatypes."""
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

    def check_suitability(self) -> Dict[str, Any]:
        """Evaluates whether dataset is longitudinal and customer-tracked for repeat purchase ML."""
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
                "reason": f"Repeat purchase ML requires customer accounts and transaction timestamps. Missing: {', '.join(missing)}.",
                "missing_fields": missing,
                "recommendation": "Upload an e-commerce or customer transaction log spanning multiple months.",
            }

        valid_df = self.df.dropna(subset=[cust_col, date_col])
        # Filter guest placeholders
        non_guest = valid_df[~valid_df[cust_col].astype(str).str.startswith("GUEST_")]
        if non_guest.empty or non_guest[cust_col].nunique() < 20:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": "Dataset has fewer than 20 non-guest customers. Machine learning classification requires a larger sample.",
                "missing_fields": ["sufficient_customer_population"],
                "recommendation": "Provide a dataset with a larger base of distinct customers.",
            }

        min_date = non_guest[date_col].min()
        max_date = non_guest[date_col].max()
        span_days = int((max_date - min_date).days)

        if span_days < 60:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": f"Dataset temporal span is only {span_days} days. Repeat purchase prediction requires at least 60 days (to support a 30-day observation window and a 30-day prediction window).",
                "missing_fields": ["longitudinal_span_60_days"],
                "recommendation": "Provide transaction data covering at least 2-3 consecutive months.",
            }

        return {
            "is_supported": True,
            "status": "SUPPORTED",
            "span_days": span_days,
            "customer_count": int(non_guest[cust_col].nunique()),
            "min_date": str(min_date),
            "max_date": str(max_date),
        }

    def prepare_features_and_target(
        self, prediction_window_days: int = 30
    ) -> Tuple[pd.DataFrame, pd.Series, Dict[str, Any]]:
        """
        Constructs observation window features and future window binary target.
        Enforces strict temporal boundary to eliminate future data leakage.
        """
        cust_col = self.mappings["customer_col"]
        date_col = self.mappings["date_col"]
        rev_col = self.mappings["revenue_col"]
        qty_col = self.mappings.get("quantity_col")
        trans_col = self.mappings.get("transaction_col")

        valid_df = self.df.dropna(subset=[cust_col, date_col]).copy()
        clean_df = valid_df[~valid_df[cust_col].astype(str).str.startswith("GUEST_")]

        max_date = clean_df[date_col].max()
        cutoff_date = max_date - pd.Timedelta(days=prediction_window_days)

        # Observation window: strictly on or before cutoff date
        obs_df = clean_df[clean_df[date_col] <= cutoff_date].copy()
        # Prediction window: strictly after cutoff date. Only real purchases (revenue > 0) count as a
        # repurchase; a cancellation or return in the window is not a return visit.
        pred_df = clean_df[(clean_df[date_col] > cutoff_date) & (clean_df[rev_col] > 0)].copy()

        obs_customers = obs_df[cust_col].unique()
        pred_customers = set(pred_df[cust_col].unique())

        if len(obs_customers) < 10:
            raise InsufficientHistory(
                f"Only {len(obs_customers)} customers purchased on or before the cutoff "
                f"{cutoff_date.strftime('%Y-%m-%d')}; at least 10 are needed to train a model.")

        # Vectorized groupby aggregation on observation window
        agg_kwargs = {
            "last_date": (date_col, "max"),
            "first_date": (date_col, "min"),
        }
        if rev_col and rev_col in obs_df.columns:
            agg_kwargs["monetary_total"] = (rev_col, "sum")
        else:
            agg_kwargs["monetary_total"] = (date_col, "count")

        if trans_col and trans_col in obs_df.columns:
            agg_kwargs["frequency"] = (trans_col, "nunique")
        else:
            agg_kwargs["frequency"] = (date_col, "count")

        if qty_col and qty_col in obs_df.columns:
            agg_kwargs["total_quantity"] = (qty_col, "sum")
        else:
            agg_kwargs["total_quantity"] = (date_col, "count")

        feature_df = obs_df.groupby(cust_col, as_index=False).agg(**agg_kwargs)
        feature_df["recency_days"] = (cutoff_date - feature_df["last_date"]).dt.days.clip(lower=0)
        feature_df["tenure_days"] = (cutoff_date - feature_df["first_date"]).dt.days.clip(lower=0)
        feature_df["monetary_total"] = feature_df["monetary_total"].round(2)
        feature_df["monetary_avg"] = (feature_df["monetary_total"] / feature_df["frequency"].clip(lower=1)).round(2)
        feature_df["target"] = feature_df[cust_col].isin(pred_customers).astype(int)
        X = feature_df[[
            "recency_days",
            "tenure_days",
            "frequency",
            "monetary_total",
            "monetary_avg",
            "total_quantity",
        ]]
        y = feature_df["target"]

        window_meta = {
            "prediction_window_days": prediction_window_days,
            "observation_start": clean_df[date_col].min().strftime("%Y-%m-%d"),
            "cutoff_date": cutoff_date.strftime("%Y-%m-%d"),
            "prediction_start_exclusive": cutoff_date.strftime("%Y-%m-%d"),
            "max_date": max_date.strftime("%Y-%m-%d"),
            "observation_window": "Features use only lines dated on or before cutoff_date.",
            "prediction_window": f"Target = 1 if the customer has a purchase (revenue > 0) after cutoff_date, up to max_date ({prediction_window_days} days).",
            "total_observation_customers": len(feature_df),
            "repurchased_customers": int(y.sum()),
            "not_repurchased_customers": int(len(y) - y.sum()),
            "repurchase_rate_pct": round((y.sum() / len(y)) * 100, 2),
        }

        return X, y, window_meta

    def train_and_evaluate(self, prediction_window_days: int = 30, random_state: int = 42) -> Dict[str, Any]:
        """
        Trains and benchmarks Baseline, Logistic Regression, and Random Forest models.
        """
        suitability = self.check_suitability()
        if not suitability["is_supported"]:
            return suitability

        try:
            X, y, window_meta = self.prepare_features_and_target(prediction_window_days)
        except InsufficientHistory as exc:
            return {
                "is_supported": False,
                "status": "INSUFFICIENT_HISTORY",
                "reason": str(exc),
                "missing_fields": ["sufficient_observation_window_customers"],
                "recommendation": "Use a shorter prediction window or a dataset with more customer history before the cutoff.",
            }

        # Check target class distribution
        pos_count = int(y.sum())
        neg_count = len(y) - pos_count
        if pos_count == 0 or neg_count == 0:
            return {
                "is_supported": False,
                "status": "NOT_SUPPORTED",
                "reason": f"Prediction window has only 1 class ({pos_count} positive, {neg_count} negative). Cannot train classification model.",
                "window_metadata": window_meta,
            }

        # Train / Test split (80% train, 20% test)
        can_stratify = (pos_count >= 2 and neg_count >= 2)
        X_train, X_test, y_train, y_test = train_test_split(
            X,
            y,
            test_size=0.20,
            random_state=random_state,
            stratify=y if can_stratify else None,
        )

        # 1. Baseline Model (Prior probability / majority class)
        baseline = DummyClassifier(strategy="prior")
        baseline.fit(X_train, y_train)
        y_pred_base = baseline.predict(X_test)
        base_acc = round(float(accuracy_score(y_test, y_pred_base)), 4)
        base_prob = baseline.predict_proba(X_test)[:, 1] if len(np.unique(y_train)) > 1 else y_pred_base
        base_auc = _auc(y_test, base_prob)

        # 2. Model 1: Logistic Regression with StandardScaler
        scaler = StandardScaler()
        X_train_scaled = scaler.fit_transform(X_train)
        X_test_scaled = scaler.transform(X_test)

        lr = LogisticRegression(max_iter=1000, random_state=random_state, class_weight="balanced")
        lr.fit(X_train_scaled, y_train)
        y_pred_lr = lr.predict(X_test_scaled)
        y_prob_lr = lr.predict_proba(X_test_scaled)[:, 1] if len(np.unique(y_train)) > 1 else y_pred_lr

        cm_lr = confusion_matrix(y_test, y_pred_lr)
        tn_lr, fp_lr, fn_lr, tp_lr = cm_lr.ravel() if cm_lr.shape == (2, 2) else (0, 0, 0, 0)

        lr_metrics = {
            "accuracy": round(float(accuracy_score(y_test, y_pred_lr)), 4),
            "precision": round(float(precision_score(y_test, y_pred_lr, zero_division=0)), 4),
            "recall": round(float(recall_score(y_test, y_pred_lr, zero_division=0)), 4),
            "f1_score": round(float(f1_score(y_test, y_pred_lr, zero_division=0)), 4),
            "roc_auc": _auc(y_test, y_prob_lr),
            "confusion_matrix": {
                "true_positive": int(tp_lr),
                "false_positive": int(fp_lr),
                "true_negative": int(tn_lr),
                "false_negative": int(fn_lr),
            },
        }

        # Logistic Regression feature coefficients
        lr_coefs = []
        for feat_name, coef in zip(X.columns, lr.coef_[0]):
            lr_coefs.append({
                "feature": feat_name,
                "coefficient": round(float(coef), 4),
                "odds_ratio": round(float(np.exp(coef)), 4),
                "impact": "increases_repurchase" if coef > 0 else "decreases_repurchase",
            })
        lr_coefs.sort(key=lambda x: abs(x["coefficient"]), reverse=True)

        # 3. Model 2: Random Forest Classifier
        rf = RandomForestClassifier(n_estimators=100, max_depth=6, random_state=random_state, class_weight="balanced")
        rf.fit(X_train, y_train)
        y_pred_rf = rf.predict(X_test)
        y_prob_rf = rf.predict_proba(X_test)[:, 1] if len(np.unique(y_train)) > 1 else y_pred_rf

        cm_rf = confusion_matrix(y_test, y_pred_rf)
        tn_rf, fp_rf, fn_rf, tp_rf = cm_rf.ravel() if cm_rf.shape == (2, 2) else (0, 0, 0, 0)

        rf_metrics = {
            "accuracy": round(float(accuracy_score(y_test, y_pred_rf)), 4),
            "precision": round(float(precision_score(y_test, y_pred_rf, zero_division=0)), 4),
            "recall": round(float(recall_score(y_test, y_pred_rf, zero_division=0)), 4),
            "f1_score": round(float(f1_score(y_test, y_pred_rf, zero_division=0)), 4),
            "roc_auc": _auc(y_test, y_prob_rf),
            "confusion_matrix": {
                "true_positive": int(tp_rf),
                "false_positive": int(fp_rf),
                "true_negative": int(tn_rf),
                "false_negative": int(fn_rf),
            },
        }

        # Random Forest Gini feature importances - strictly normalized
        rf_importances = []
        raw_importances = rf.feature_importances_
        sum_imp = float(raw_importances.sum())
        norm_importances = raw_importances / sum_imp if sum_imp > 0 else raw_importances
        for feat_name, imp in zip(X.columns, norm_importances):
            rf_importances.append({
                "feature": feat_name,
                "importance": round(float(imp), 4),
                "importance_pct": round(float(imp * 100), 2),
            })
        rf_importances.sort(key=lambda x: x["importance"], reverse=True)

        # Model comparison summary table
        comparison = [
            {
                "model": "Baseline (Majority Class)",
                "accuracy": base_acc,
                "precision": 0.0,
                "recall": 0.0,
                "f1_score": 0.0,
                "roc_auc": base_auc,
                "note": "Represents non-learning prior probability baseline without feature conditioning.",
            },
            {
                "model": "Logistic Regression (Balanced)",
                "accuracy": lr_metrics["accuracy"],
                "precision": lr_metrics["precision"],
                "recall": lr_metrics["recall"],
                "f1_score": lr_metrics["f1_score"],
                "roc_auc": lr_metrics["roc_auc"],
                "note": "Linear model with StandardScaler and balanced class weights.",
            },
            {
                "model": "Random Forest (Depth=6)",
                "accuracy": rf_metrics["accuracy"],
                "precision": rf_metrics["precision"],
                "recall": rf_metrics["recall"],
                "f1_score": rf_metrics["f1_score"],
                "roc_auc": rf_metrics["roc_auc"],
                "note": "Non-linear ensemble model capturing feature interactions.",
            },
        ]

        lr_auc, rf_auc = lr_metrics["roc_auc"], rf_metrics["roc_auc"]
        if lr_auc is None or rf_auc is None:
            # One-class test split: AUC is undefined, so no model is ranked on it
            best_model = None
            metric_note = "ROC-AUC is undefined because the test split contains a single class; no best model is selected."
            interpretation = metric_note
        else:
            best_model = "Logistic Regression" if lr_auc >= rf_auc else "Random Forest"
            max_auc = max(lr_auc, rf_auc)
            metric_note = None
            versus = (
                f"above the majority-class baseline ROC-AUC of {base_auc:.3f}" if max_auc > base_auc
                else f"which does not beat the majority-class baseline ROC-AUC of {base_auc:.3f}"
            )
            interpretation = f"The {best_model} model achieved the highest ROC-AUC of {max_auc:.3f}, {versus}."
        interpretation += (
            f" The top predictive signal is '{rf_importances[0]['feature']}' ({rf_importances[0]['importance_pct']}% relative importance), "
            f"followed by '{rf_importances[1]['feature']}'."
        )

        return {
            "is_supported": True,
            "status": "SUCCESS",
            "window_metadata": window_meta,
            "selection_criterion": "ROC-AUC (area under receiver operating characteristic curve, selected for robust discrimination under class imbalance)",
            "train_test_split": {
                "train_samples": len(X_train),
                "test_samples": len(X_test),
                "train_positive": int(y_train.sum()),
                "train_negative": int(len(y_train) - y_train.sum()),
                "test_positive": int(y_test.sum()),
                "test_negative": int(len(y_test) - y_test.sum()),
                "train_repurchase_rate_pct": round((y_train.sum() / len(y_train)) * 100, 2),
                "test_repurchase_rate_pct": round((y_test.sum() / len(y_test)) * 100, 2),
                "stratified": can_stratify,
                "target_window": f"Forward {prediction_window_days}-day repurchase strictly after {window_meta['cutoff_date']}",
                "evaluation_method": (
                    "Stratified out-of-sample holdout test split (80/20)" if can_stratify
                    else "Random (non-stratified) out-of-sample holdout split (80/20)"
                ),
                "leakage_guard": "Strict observation window eliminates future information from predictive features; the scaler is fit on the training split only.",
            },
            "class_balance": {
                "positive": pos_count,
                "negative": neg_count,
                "positive_rate_pct": window_meta["repurchase_rate_pct"],
            },
            "metric_note": metric_note,
            "best_performing_model": best_model,
            "models": {
                "baseline": {"accuracy": base_acc, "roc_auc": base_auc},
                "logistic_regression": lr_metrics,
                "random_forest": rf_metrics,
            },
            "model_comparison": comparison,
            "feature_importance": {
                "logistic_regression_coefficients": lr_coefs,
                "random_forest_importances": rf_importances,
            },
            "academic_interpretation": interpretation,
        }
