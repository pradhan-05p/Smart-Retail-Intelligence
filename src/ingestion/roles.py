"""
Canonical column roles for retail transaction-line datasets, header aliases and
feature capabilities derived from a column-role mapping.

Header matching works on a normalised form of the header (lower case, only
letters and digits), so "Customer ID", "customer_id" and " CustomerID " are
equivalent. Matches are tiered:

    tier 1  exact canonical name or Online Retail II original name  (confidence 1.0)
    tier 2  common synonym                                         (confidence 0.85)
    tier 3  partial/substring match                                (confidence 0.5, needs confirmation)

A role is only assigned automatically when exactly one plausible column matches
at the best tier; otherwise it is reported as ambiguous and left for the user.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


def normalize_header(name: str) -> str:
    """'Customer ID' -> 'customerid'; used only for matching, never for storage paths/SQL."""
    return re.sub(r"[^0-9a-z]+", "", str(name).lower())


@dataclass(frozen=True)
class RoleSpec:
    key: str
    label: str
    kind: str          # identifier | text | decimal | timestamp | calendar_int | calendar_name | calendar_period
    group: str         # core | optional | calendar_check
    description: str
    exact: Tuple[str, ...] = ()
    common: Tuple[str, ...] = ()
    partial: Tuple[str, ...] = ()
    required: bool = False


ROLE_SPECS: Tuple[RoleSpec, ...] = (
    RoleSpec(
        "invoice_no", "Invoice / transaction number", "identifier", "core",
        "Identifies the invoice (basket) a line belongs to. Kept as text; 'C' prefix marks cancellations.",
        exact=("invoiceno", "invoice", "invoicenumber", "invoiceid"),
        common=("transactionid", "transactionno", "transactionnumber", "orderid", "orderno", "ordernumber",
                "receiptid", "receiptno", "receiptnumber", "billno", "billnumber", "ticketid", "basketid"),
        partial=("invoice", "transaction", "receipt"),
        required=True,
    ),
    RoleSpec(
        "stock_code", "Product code / SKU", "identifier", "core",
        "Natural product identifier. Kept as text so leading zeros and letters are preserved.",
        exact=("stockcode", "stockno", "sku"),
        common=("productcode", "productid", "itemcode", "itemid", "itemno", "itemnumber", "articleno",
                "articlecode", "articleid", "partnumber", "partno", "upc", "ean", "barcode"),
        partial=("sku", "stockcode", "productcode", "itemcode", "productid"),
        required=True,
    ),
    RoleSpec(
        "description", "Product description", "text", "core",
        "Line-level product description; the product dimension keeps the most frequent one per SKU.",
        exact=("description",),
        common=("productdescription", "productname", "itemdescription", "itemname", "desc", "productdesc",
                "producttitle", "title", "itemdesc", "articlename"),
        partial=("description", "productname", "itemname"),
    ),
    RoleSpec(
        "quantity", "Quantity", "decimal", "core",
        "Units on the line. Negative values usually denote returns/cancellations.",
        exact=("quantity", "qty"),
        common=("units", "unitssold", "quantitysold", "qtysold", "unitcount", "itemcount", "quantityordered",
                "qtyordered"),
        partial=("quantity", "qty"),
        required=True,
    ),
    RoleSpec(
        "invoice_date", "Invoice date/time", "timestamp", "core",
        "Transaction timestamp. All calendar attributes are derived from this value.",
        exact=("invoicedate", "invoicedatetime", "invoicetimestamp"),
        common=("date", "datetime", "timestamp", "transactiondate", "transactiondatetime", "transactiontime",
                "orderdate", "orderdatetime", "purchasedate", "saledate", "salesdate", "invoicetime",
                "timestamputc", "createdat", "orderedat"),
        partial=("date", "timestamp", "datetime"),
        required=True,
    ),
    RoleSpec(
        "unit_price", "Unit price", "decimal", "core",
        "Price per unit. Line revenue is computed as quantity x unit price.",
        exact=("unitprice", "price"),
        common=("priceperunit", "itemprice", "sellingprice", "saleprice", "salesprice", "unitcost",
                "unitsaleprice", "listprice"),
        partial=("price",),
    ),
    RoleSpec(
        "customer_id", "Customer ID", "identifier", "core",
        "Customer account identifier. Missing values are kept as an explicit Unknown customer.",
        exact=("customerid", "customer"),
        common=("customerno", "customernumber", "customercode", "custid", "custno", "clientid", "accountid",
                "accountno", "memberid", "userid", "buyerid", "shopperid"),
        partial=("customer", "cust", "client"),
    ),
    RoleSpec(
        "country", "Country", "text", "core",
        "Geography of the sale. Missing values map to an explicit Unknown geography member.",
        exact=("country",),
        common=("countryname", "customercountry", "billingcountry", "shippingcountry", "shipcountry", "nation"),
        partial=("country",),
    ),
    RoleSpec(
        "revenue", "Line revenue (as supplied)", "decimal", "optional",
        "Supplied line total. Compared against quantity x unit price; used as revenue only when no unit price is mapped.",
        exact=("totalrevenue", "revenue", "linerevenue", "linetotal"),
        common=("totalprice", "totalamount", "amount", "salesamount", "sales", "total", "lineamount",
                "extendedprice", "netsales", "linevalue", "totalsales", "revenueamount"),
        partial=("revenue", "amount"),
    ),
    RoleSpec(
        "category", "Product category", "text", "optional",
        "Optional product grouping; the product dimension keeps the most frequent category per SKU.",
        exact=("category",),
        common=("productcategory", "itemcategory", "categoryname", "department", "dept", "productline",
                "productgroup", "subcategory"),
        partial=("category",),
    ),
    # Supplied calendar attributes: only checked against the parsed timestamp, never used as data.
    RoleSpec("year", "Year (supplied)", "calendar_int", "calendar_check",
             "Checked against the year of the parsed timestamp.",
             exact=("year",), common=("yr", "invoiceyear", "orderyear", "salesyear")),
    RoleSpec("quarter", "Quarter (supplied)", "calendar_int", "calendar_check",
             "Checked against the quarter (1-4) of the parsed timestamp.",
             exact=("quarter",), common=("qtr", "invoicequarter", "orderquarter")),
    RoleSpec("month", "Month number (supplied)", "calendar_int", "calendar_check",
             "Checked against the month (1-12) of the parsed timestamp.",
             exact=("month",), common=("monthnumber", "monthno", "monthnum", "invoicemonth", "ordermonth")),
    RoleSpec("month_name", "Month name (supplied)", "calendar_name", "calendar_check",
             "Checked against the English month name of the parsed timestamp.",
             exact=("monthname",), common=("invoicemonthname",)),
    RoleSpec("day", "Day of month (supplied)", "calendar_int", "calendar_check",
             "Checked against the day of month of the parsed timestamp.",
             exact=("day",), common=("dayofmonth", "dom", "invoiceday")),
    RoleSpec("day_of_week", "Day of week (supplied)", "calendar_name", "calendar_check",
             "Checked against the weekday of the parsed timestamp (names or numbers; numbering convention detected).",
             exact=("dayofweek",), common=("weekday", "dow", "dayname", "weekdayname")),
    RoleSpec("hour", "Hour (supplied)", "calendar_int", "calendar_check",
             "Checked against the hour (0-23) of the parsed timestamp.",
             exact=("hour",), common=("hourofday", "hr", "invoicehour")),
    RoleSpec("year_month", "Year-month (supplied)", "calendar_period", "calendar_check",
             "Checked against YYYY-MM of the parsed timestamp.",
             exact=("yearmonth",), common=("period", "invoiceperiod", "invoiceyearmonth")),
)

ROLES: Dict[str, RoleSpec] = {spec.key: spec for spec in ROLE_SPECS}
CORE_ROLES = [s.key for s in ROLE_SPECS if s.group == "core"]
OPTIONAL_ROLES = [s.key for s in ROLE_SPECS if s.group == "optional"]
CALENDAR_ROLES = [s.key for s in ROLE_SPECS if s.group == "calendar_check"]

# Roles that must be mapped to load a retail transaction-line warehouse.
# Revenue needs either a unit price or a supplied line revenue (checked separately).
REQUIRED_ROLES = [s.key for s in ROLE_SPECS if s.required]

# Assignment priority when one column could serve several roles at the same tier.
ROLE_PRIORITY = [
    "invoice_date", "invoice_no", "stock_code", "quantity", "unit_price", "customer_id",
    "country", "description", "revenue", "category",
    "year", "quarter", "month", "month_name", "day", "day_of_week", "hour", "year_month",
]

TIER_CONFIDENCE = {1: 1.0, 2: 0.85, 3: 0.5}


def match_tier(spec: RoleSpec, normalized: str) -> Optional[int]:
    if not normalized:
        return None
    if normalized in spec.exact:
        return 1
    if normalized in spec.common:
        return 2
    for token in spec.partial:
        if token and token in normalized:
            return 3
    return None


# ── Capabilities ────────────────────────────────────────────────────────────

@dataclass
class Capability:
    key: str
    label: str
    requires: List[str] = field(default_factory=list)
    note: str = ""


CAPABILITY_SPECS: Tuple[Capability, ...] = (
    Capability("warehouse", "Star-schema warehouse load", REQUIRED_ROLES + ["unit_price|revenue"]),
    Capability("eda", "Overview & exploratory analysis", ["warehouse"]),
    Capability("olap", "3D OLAP cube (time x geography x product)", ["warehouse"],
               note="Without a country column every line belongs to the Unknown geography member."),
    Capability("product_descriptions", "Product descriptions", ["description"]),
    Capability("geography", "Geographic breakdown", ["country"]),
    Capability("customers", "Customer distribution & Pareto analysis", ["customer_id"]),
    Capability("rfm", "RFM customer segmentation", ["customer_id"]),
    Capability("repeat_purchase", "Repeat-purchase prediction", ["customer_id"]),
    Capability("market_basket", "Market basket analysis", ["invoice_no", "stock_code"]),
    Capability("category", "Category distribution", ["category"]),
    Capability("revenue_reconciliation", "Supplied revenue vs quantity x price check",
               ["revenue", "unit_price", "quantity"]),
    Capability("calendar_checks", "Supplied calendar attribute checks", ["calendar"]),
)


def evaluate_capabilities(mapping: Dict[str, Optional[int]]) -> Dict[str, Dict[str, object]]:
    """Feature availability implied by a mapping (data-dependent minimums are checked by engines)."""
    mapped = {role for role, col in mapping.items() if col is not None}
    result: Dict[str, Dict[str, object]] = {}

    def has(req: str) -> bool:
        if req == "warehouse":
            return bool(result.get("warehouse", {}).get("enabled"))
        if req == "calendar":
            return any(r in mapped for r in CALENDAR_ROLES)
        if "|" in req:
            return any(part in mapped for part in req.split("|"))
        return req in mapped

    for cap in CAPABILITY_SPECS:
        missing = [req for req in cap.requires if not has(req)]
        enabled = not missing
        reason = ""
        if missing:
            labels = []
            for req in missing:
                if req == "warehouse":
                    labels.append("a loadable warehouse")
                elif req == "calendar":
                    labels.append("a supplied calendar column")
                elif "|" in req:
                    labels.append(" or ".join(ROLES[p].label for p in req.split("|")))
                else:
                    labels.append(ROLES[req].label)
            reason = "Requires " + ", ".join(labels) + "."
        elif cap.key == "olap" and "country" not in mapped:
            reason = cap.note
        result[cap.key] = {"label": cap.label, "enabled": enabled, "reason": reason}
    return result


def role_catalog() -> List[Dict[str, object]]:
    """Public description of every role (for the mapping UI)."""
    return [
        {
            "key": s.key,
            "label": s.label,
            "kind": s.kind,
            "group": s.group,
            "required": s.required,
            "description": s.description,
        }
        for s in ROLE_SPECS
    ]
