# Retail Dataset Profiling & Analytical Suitability Assessment

**File:** `online_retail_II.xlsx` (43.51 MB)  
**Total Records Profiled:** 10,000 rows | **Total Columns:** 8  
**Excel Sheets:** ['Year 2009-2010', 'Year 2010-2011']  

---

## 1. Canonical Schema Mapping

| Canonical Field | Source Column | Status | Confidence |
| :--- | :--- | :--- | :--- |
| `invoice_no` | `Invoice` | ✅ Mapped | 95% |
| `stock_code` | `StockCode` | ✅ Mapped | 100% |
| `description` | `Description` | ✅ Mapped | 100% |
| `quantity` | `Quantity` | ✅ Mapped | 100% |
| `invoice_date` | `InvoiceDate` | ✅ Mapped | 100% |
| `unit_price` | `Price` | ✅ Mapped | 95% |
| `customer_id` | `Customer ID` | ✅ Mapped | 100% |
| `country` | `Country` | ✅ Mapped | 100% |

**Unmapped Source Columns:** None  

---

## 2. Data Quality & Distribution Metrics

- **Unique Invoices:** 458 (Multi-item baskets: 79.3%)
- **Unique Customers:** 321 (Missing Customer IDs: 2,805 / 28.05%)
- **Unique Products / SKUs:** 2,129 (Service / postage items: 35)
- **Cancellations ('C' prefix):** 175 rows (1.75%)
- **Non-Positive Quantities:** 193 rows (1.93%)
- **Non-Positive Unit Prices:** 28 rows (0.28%)
- **Exact Duplicate Rows:** 94 rows (0.94%)
- **Date Range:** 2009-12-01T07:45:00 to 2009-12-04T09:43:00 (3 days / 0.1 months)

---

## 3. Analytical Workload Suitability Assessments

| Analytical Workload | Status | Assessment Summary |
| :--- | :--- | :--- |
| **Preprocessing And Data Quality** | 🟢 SUPPORTED | Fully supported. Dataset contains necessary identifiers, timestamps, and measures for standard 11-step retail cleaning. |
| **Exploratory Data Analysis** | 🟢 SUPPORTED | Supported: Can compute monthly revenue trends, volume distributions, weekday seasonality, and geographic breakdowns. |
| **Product Frequency And Sales** | 🟢 SUPPORTED | Supported: Can evaluate top products by revenue, unit volume, and transaction frequency. |
| **Customer Rfm Segmentation** | 🟢 SUPPORTED | Supported: 321 distinct customers available for Recency, Frequency, and Monetary clustering. |
| **Repeat Purchase Prediction** | 🔴 UNSUPPORTED | Unsupported: Insufficient longitudinal observation span (3 days). At least 120 days needed to form historical feature windows plus 30-day target window. |
| **Market Basket Analysis Apriori** | 🟢 SUPPORTED | Supported: 79.3% of invoices contain 2 or more distinct SKUs, enabling robust Apriori association rule discovery. |
| **Star Schema Warehousing** | 🟢 SUPPORTED | Supported: Full star-schema warehouse can be implemented (dim_date, dim_product, dim_customer, dim_geography, and fact_sales). |
| **Olap Multidimensional Analysis** | 🟢 SUPPORTED | Supported: Multi-dimensional roll-up, drill-down, slice, dice, and pivot operations supported across Date, Product, Customer, and Geography. |

### Key Analytical Risks & Leakage Guardrails

- **Preprocessing And Data Quality:**
  - ⚠️ High proportion of missing customer IDs (28.05%). Cleaning pipeline must drop or quarantine these rows before customer-level analytics.
- **Exploratory Data Analysis:**
  - ⚠️ Raw data contains cancellations and negative values. If EDA is executed on raw uncleaned data, total revenue will be overstated or distorted by uncompleted transactions.
- **Product Frequency And Sales:**
  - ⚠️ Detected 35 service/postage/manual entries (e.g. POST, MANUAL, D, M). These should be separated from physical merchandise in product rankings.
- **Customer Rfm Segmentation:**
  - ⚠️ Date span is short (3 days). RFM recency resolution improves with at least 180-365 days of transactions.
  - ⚠️ Monetary value in retail follows a heavy right-skewed distribution. Log-scaling (log1p) and standard scaling are required before K-Means clustering.
- **Repeat Purchase Prediction:**
  - ⚠️ CRITICAL DATA LEAKAGE RISK: All features (recency, lifetime spend, 90-day activity) must be calculated strictly BEFORE the snapshot cutoff date. Future transactions must only be used to derive the binary 30-day target.
  - ⚠️ Random train/test splitting across time causes look-ahead leakage. Temporal splitting (train on earlier cutoffs, test on later cutoffs) is required.
- **Market Basket Analysis Apriori:**
  - ⚠️ Service codes like POSTAGE, MANUAL, and AMAZONFEE exist in dataset. If not filtered, they will artificially appear as top association antecedents/consequents.
  - ⚠️ Association does not imply causation. High lift indicates statistical co-occurrence, not customer inducement.