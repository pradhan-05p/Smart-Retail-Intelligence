"""
Offline benchmark preparation.

``PreprocessingPipeline`` is the pandas reference implementation of the project's
retail cleaning rules that produced the bundled ``online_retail_cleaned.csv`` from the
original Online Retail II workbook. The application itself ingests data only through
``src/ingestion`` (which implements the same rules in SQL; a test checks that both
agree on the same input).
"""

from src.preprocessing.pipeline import PreprocessingPipeline

__all__ = ["PreprocessingPipeline"]
