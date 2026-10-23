"""
Schema Detection and Mapping for Retail Transaction Datasets.
Maps varied column naming conventions to a canonical schema.
"""

from typing import Dict, List, Optional, Tuple
import re

# Canonical retail fields
CANONICAL_FIELDS = {
    "invoice_no": "Unique transaction/invoice identifier",
    "stock_code": "Product SKU or item code",
    "description": "Product title or description",
    "quantity": "Item purchase quantity",
    "invoice_date": "Transaction timestamp/date",
    "unit_price": "Price per single unit",
    "customer_id": "Unique customer account identifier",
    "country": "Customer or transaction country/region",
}

# Optional derived or secondary fields
EXTENDED_FIELDS = {
    "total_revenue": "Calculated total revenue (Quantity * UnitPrice)",
    "year": "Transaction year",
    "month": "Transaction month number",
    "month_name": "Month name",
    "quarter": "Quarter number (1-4)",
    "day": "Day of month",
    "day_of_week": "Weekday name or number",
    "hour": "Hour of day (0-23)",
    "year_month": "Year-Month period string",
    "category": "Product category or department",
    "city": "Store or customer city location",
}

# Aliases mapping canonical field -> list of known column name variations
FIELD_ALIASES: Dict[str, List[str]] = {
    "invoice_no": [
        "invoiceno", "invoice", "invoice_no", "invoicenumber", "invoice_id",
        "invoicenum", "billno", "bill_no", "receipt_id", "order_id", "transaction_id",
        "trans_id", "invoice #", "transaction", "transactions", "trans", "tid",
        "order", "orderno", "order_no", "orders", "basket", "basket_id", "basketid",
        "bill", "cart", "cart_id", "receipt"
    ],
    "stock_code": [
        "stockcode", "stock_code", "productcode", "product_code", "sku",
        "itemcode", "item_code", "productid", "product_id", "item_id", "itemno",
        "item", "items"
    ],
    "description": [
        "description", "desc", "productdescription", "product_description",
        "product_name", "productname", "item_name", "item_desc", "itemdescription",
        "title", "product", "products", "item", "items", "article", "goods",
        "product_title", "item_description", "items_bought"
    ],
    "quantity": [
        "quantity", "qty", "units", "quantity_purchased", "unit_count", "item_count"
    ],
    "invoice_date": [
        "invoicedate", "invoice_date", "date", "datetime", "transaction_date",
        "transaction_time", "timestamp", "order_date", "purchase_date", "sale_date"
    ],
    "unit_price": [
        "unitprice", "unit_price", "price", "price_per_unit", "item_price",
        "cost_per_unit", "rate", "single_price"
    ],
    "customer_id": [
        "customerid", "customer_id", "customer id", "customer", "user_id",
        "userid", "client_id", "clientid", "account_id", "cust_id", "custid",
        "member_id"
    ],
    "country": [
        "country", "customer_country", "region", "location", "billing_country",
        "country_name", "nation"
    ],
    "total_revenue": [
        "totalrevenue", "total_revenue", "revenue", "total_price", "totalprice",
        "linetotal", "line_total", "amount", "total_amount", "sales_amount",
        "totalsales", "total_sales", "sales"
    ],
    "category": [
        "category", "item_category", "product_category", "dept", "department", "cat", "product_line"
    ],
    "city": [
        "city", "town", "municipality", "store_city", "customer_city", "location_city"
    ],
}


def normalize_col_name(col: str) -> str:
    """Normalize a column name by lowercasing, removing special characters and extra spaces."""
    cleaned = re.sub(r"[^\w\s]", "", str(col).lower().strip())
    return re.sub(r"[\s_]+", "", cleaned)


class SchemaDetector:
    """Detects and maps arbitrary dataset columns to canonical retail transaction fields."""

    def __init__(self, custom_aliases: Optional[Dict[str, List[str]]] = None):
        self.aliases = FIELD_ALIASES.copy()
        if custom_aliases:
            for field, extra_aliases in custom_aliases.items():
                if field in self.aliases:
                    self.aliases[field].extend(extra_aliases)
                else:
                    self.aliases[field] = extra_aliases

    def detect_schema(self, columns: List[str]) -> Dict[str, any]:
        """
        Analyzes a list of column names and maps them to canonical schema.
        
        Returns:
            Dict containing:
            - mapped_columns: {canonical_field: source_column}
            - reverse_mapping: {source_column: canonical_field}
            - missing_required: list of required canonical fields missing
            - missing_extended: list of optional extended fields missing
            - unmapped_columns: list of source columns not mapped to any canonical field
            - mapping_confidence: {canonical_field: confidence_score (0.0 to 1.0)}
        """
        mapped: Dict[str, str] = {}
        reverse: Dict[str, str] = {}
        confidence: Dict[str, float] = {}

        normalized_sources = {col: normalize_col_name(col) for col in columns}
        used_cols = set()

        all_fields = {**CANONICAL_FIELDS, **EXTENDED_FIELDS}

        # 1. Exact match on canonical field names
        for field in all_fields:
            for col, norm in normalized_sources.items():
                if col in used_cols:
                    continue
                if norm == normalize_col_name(field):
                    mapped[field] = col
                    reverse[col] = field
                    confidence[field] = 1.0
                    used_cols.add(col)
                    break

        # 2. Match against aliases
        for field, alias_list in self.aliases.items():
            if field in mapped:
                continue
            normalized_aliases = [normalize_col_name(a) for a in alias_list]
            for col, norm in normalized_sources.items():
                if col in used_cols:
                    continue
                if norm in normalized_aliases:
                    mapped[field] = col
                    reverse[col] = field
                    confidence[field] = 0.95
                    used_cols.add(col)
                    break

        # 3. Partial substring match for unmatched core fields
        for field, alias_list in self.aliases.items():
            if field in mapped:
                continue
            normalized_aliases = [normalize_col_name(a) for a in alias_list]
            for col, norm in normalized_sources.items():
                if col in used_cols:
                    continue
                for alias in normalized_aliases:
                    if len(alias) >= 4 and (alias in norm or norm in alias):
                        mapped[field] = col
                        reverse[col] = field
                        confidence[field] = 0.80
                        used_cols.add(col)
                        break
                if field in mapped:
                    break

        missing_required = [f for f in CANONICAL_FIELDS if f not in mapped]
        missing_extended = [f for f in EXTENDED_FIELDS if f not in mapped]
        unmapped = [col for col in columns if col not in reverse]

        is_canonical = len(missing_required) == 0

        return {
            "mapped_columns": mapped,
            "reverse_mapping": reverse,
            "missing_required": missing_required,
            "missing_extended": missing_extended,
            "unmapped_columns": unmapped,
            "mapping_confidence": confidence,
            "is_canonical": is_canonical,
        }
