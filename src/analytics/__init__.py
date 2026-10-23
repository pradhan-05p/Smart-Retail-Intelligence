"""
Analytics module for Smart Retail Intelligence Engine.
Provides Exploratory Data Analysis (EDA), RFM Customer Segmentation,
and Predictive Repeat Purchase Machine Learning.
"""

from src.analytics.dataset_resolver import DatasetResolver
from src.analytics.eda_engine import EDAEngine
# pyrefly: ignore[missing-import]
from src.analytics.rfm_engine import RFMEngine
# pyrefly: ignore[missing-import]
from src.analytics.repeat_purchase_ml import RepeatPurchaseML
from src.analytics.market_basket import MarketBasketEngine

__all__ = ["DatasetResolver", "EDAEngine", "RFMEngine", "RepeatPurchaseML", "MarketBasketEngine"]
