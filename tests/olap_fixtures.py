"""
Deterministic OLAP fixtures and an independent oracle (test code only).

Each fixture is built as a list of row dicts and rendered to CSV; the same rows feed
an oracle written with plain Python ``Decimal`` arithmetic, which never touches SQL
or the engine. Tests compare engine results with the oracle.

* ``alpha`` - alphanumeric / zero-prefixed stock codes, a product without
  description, sub-penny prices (0.001, 0.333), cancellations (negative quantities),
  a combination whose lines net to exactly zero, rows without a country (Unknown
  member) next to a real country named "Unknown", rows without a customer, sparse
  geography (Germany trades in one month only), an invoice number that spans two
  days and two years (distinct-invoice non-additivity), two calendar years.
* ``beta``  - a second, independent dataset (different countries, products, year).
* ``nogeo`` - no country and no customer column.
* ``wide``  - 40 products x 24 countries, to exercise top-N and "Other".
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Dict, Iterable, List, Optional

HEADER = ["Invoice", "StockCode", "Description", "Quantity", "InvoiceDate", "Price", "Customer ID", "Country"]


@dataclass(frozen=True)
class Row:
    invoice: str
    stock_code: str
    description: str
    quantity: int
    ts: datetime
    price: str
    customer: Optional[str]
    country: Optional[str]

    @property
    def revenue(self) -> Decimal:
        return Decimal(self.quantity) * Decimal(self.price)

    @property
    def day(self) -> str:
        return self.ts.strftime("%Y-%m-%d")

    @property
    def month(self) -> str:
        return self.ts.strftime("%Y-%m")

    @property
    def quarter(self) -> str:
        return f"{self.ts.year:04d}-Q{(self.ts.month - 1) // 3 + 1}"

    @property
    def year(self) -> str:
        return f"{self.ts.year:04d}"

    def time_key(self, level: str) -> str:
        return {"year": self.year, "quarter": self.quarter, "month": self.month, "day": self.day}[level]


def to_csv(rows: Iterable[Row], *, geo: bool = True, customer: bool = True) -> str:
    cols = [c for c in HEADER if (geo or c != "Country") and (customer or c != "Customer ID")]
    out = [",".join(cols)]
    for r in rows:
        values = {
            "Invoice": r.invoice, "StockCode": r.stock_code,
            "Description": '"' + r.description.replace('"', '""') + '"' if r.description else "",
            "Quantity": str(r.quantity), "InvoiceDate": r.ts.strftime("%Y-%m-%d %H:%M:%S"), "Price": r.price,
            "Customer ID": r.customer or "", "Country": r.country or "",
        }
        out.append(",".join(values[c] for c in cols))
    return "\n".join(out) + "\n"


# ── fixtures ─────────────────────────────────────────────────────────────────

ALPHA_PRODUCTS = [
    ("0042A", "ZERO-PREFIXED SKU", "1.25"), ("85123A", "WHITE HANGING HEART T-LIGHT HOLDER", "2.55"),
    ("71053", "WHITE METAL LANTERN", "3.39"), ("22423", "REGENCY CAKESTAND 3 TIER", "12.75"),
    ("84879", "ASSORTED COLOUR BIRD ORNAMENT", "1.69"), ("21212", "PACK OF 72 RETROSPOT CAKE CASES", "0.55"),
    ("85099B", "JUMBO BAG RED RETROSPOT", "2.08"), ("47566", "PARTY BUNTING", "4.95"),
    ("20725", "LUNCH BAG RED RETROSPOT", "1.65"), ("23084", "RABBIT NIGHT LIGHT", "2.08"),
    ("A1-B2", "", "0.333"), ("PADS", "PADS TO MATCH ALL CUSHIONS", "0.001"),
]
ALPHA_COUNTRIES = ["United Kingdom", "France", "EIRE", "Netherlands", "Unknown", None]


def alpha_rows(seed: int = 11) -> List[Row]:
    rng = random.Random(seed)
    rows: List[Row] = []
    start = datetime(2010, 11, 1, 9, 0)
    for i in range(420):
        country = ALPHA_COUNTRIES[rng.randrange(len(ALPHA_COUNTRIES))]
        day = rng.randrange(151)
        if country == "Unknown":
            day = 30 + rng.randrange(31)  # the real country "Unknown" only trades in December 2010
        ts = start + timedelta(days=day, hours=rng.randrange(9), minutes=rng.randrange(60))
        cancel = rng.random() < 0.06
        invoice = ("C" if cancel else "") + str(560000 + i)
        customer = None if rng.random() < 0.05 else str(13000 + rng.randrange(30))
        for code, desc, price in rng.sample(ALPHA_PRODUCTS, rng.randrange(1, 4)):
            qty = rng.randrange(1, 13) * (-1 if cancel else 1)
            rows.append(Row(invoice, code, desc, qty, ts, price, customer, country))
    # Germany: a sparse member, one month only.
    for i in range(6):
        ts = datetime(2011, 2, 3 + i, 11, 0)
        rows.append(Row(str(570000 + i), "22423", "REGENCY CAKESTAND 3 TIER", 2 + i, ts, "12.75", "13001", "Germany"))
    # A combination whose lines net to exactly zero (observed, value 0).
    zero_ts = datetime(2011, 1, 10, 10, 0)
    rows.append(Row("580001", "ZERO1", "NET ZERO ITEM", 3, zero_ts, "4.95", "13002", "France"))
    rows.append(Row("C580002", "ZERO1", "NET ZERO ITEM", -3, zero_ts, "4.95", "13002", "France"))
    # One invoice number on two days in two years: distinct invoices are not additive over time.
    rows.append(Row("590001", "71053", "WHITE METAL LANTERN", 1, datetime(2010, 12, 31, 16, 0), "3.39", "13003", "France"))
    rows.append(Row("590001", "71053", "WHITE METAL LANTERN", 2, datetime(2011, 1, 1, 9, 0), "3.39", "13003", "France"))
    return rows


def beta_rows(seed: int = 5) -> List[Row]:
    rng = random.Random(seed)
    products = [("B-001", "BLUE MUG", "3.10"), ("B-002", "BLUE PLATE", "5.25"), ("B-003", "BLUE BOWL", "4.40")]
    rows = []
    for i in range(90):
        ts = datetime(2012, 3, 1, 10, 0) + timedelta(days=rng.randrange(60))
        country = ["Spain", "Norway"][i % 2]
        for code, desc, price in rng.sample(products, rng.randrange(1, 3)):
            rows.append(Row(str(910000 + i), code, desc, rng.randrange(1, 6), ts, price, str(20000 + i % 9), country))
    return rows


def nogeo_rows() -> List[Row]:
    rows = []
    for i in range(40):
        ts = datetime(2013, 1 + i % 4, 1 + i % 20, 12, 0)
        rows.append(Row(str(930000 + i), f"N{i % 5:03d}", f"ITEM {i % 5}", 1 + i % 3, ts, "2.50", None, None))
    return rows


def wide_rows(seed: int = 3) -> List[Row]:
    rng = random.Random(seed)
    products = [(f"W{n:03d}", f"WIDE ITEM {n}", f"{1 + n % 7}.{n % 100:02d}") for n in range(40)]
    countries = [f"Country {chr(65 + n)}" for n in range(24)]
    rows = []
    for i in range(700):
        ts = datetime(2014, 1, 1, 9, 0) + timedelta(days=rng.randrange(365))
        country = countries[min(int(rng.expovariate(0.25)), len(countries) - 1)]
        for code, desc, price in rng.sample(products[: 10 + rng.randrange(30)], rng.randrange(1, 4)):
            rows.append(Row(str(950000 + i), code, desc, rng.randrange(1, 9), ts, price, str(30000 + i % 50), country))
    return rows


# ── oracle ───────────────────────────────────────────────────────────────────

def totals(rows: Iterable[Row]) -> Dict[str, object]:
    rows = list(rows)
    return {
        "revenue": sum((r.revenue for r in rows), Decimal(0)),
        "quantity": sum((Decimal(r.quantity) for r in rows), Decimal(0)),
        "invoices": len({r.invoice for r in rows}),
        "lines": len(rows),
    }


def group(rows: Iterable[Row], key: Callable[[Row], object]) -> Dict[object, Dict[str, object]]:
    buckets: Dict[object, List[Row]] = defaultdict(list)
    for r in rows:
        buckets[key(r)].append(r)
    return {k: totals(v) for k, v in buckets.items()}


def as_numbers(measures: Dict[str, object]) -> Dict[str, object]:
    """Engine measures (decimal strings) -> comparable Decimals/ints."""
    return {
        "revenue": Decimal(measures["revenue"]) if measures["revenue"] is not None else None,
        "quantity": Decimal(measures["quantity"]) if measures["quantity"] is not None else None,
        "invoices": measures["invoices"],
        "lines": measures["lines"],
    }
