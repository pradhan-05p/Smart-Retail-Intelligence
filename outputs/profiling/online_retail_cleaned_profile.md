# Retail Dataset Profiling & Analytical Suitability Assessment

**File:** `online_retail_cleaned.csv` (98.65 MB)  
**Total Records Profiled:** 779,425 rows | **Total Columns:** 17  
**Excel Sheets:** N/A (CSV)  

---

## 1. Canonical Schema Mapping

| Canonical Field | Source Column | Status | Confidence |
| :--- | :--- | :--- | :--- |
| `invoice_no` | `invoice_no` | ✅ Mapped | 100% |
| `stock_code` | `stock_code` | ✅ Mapped | 100% |
| `description` | `description` | ✅ Mapped | 100% |
| `quantity` | `quantity` | ✅ Mapped | 100% |
| `invoice_date` | `invoice_date` | ✅ Mapped | 100% |
| `unit_price` | `unit_price` | ✅ Mapped | 100% |
| `customer_id` | `customer_id` | ✅ Mapped | 100% |
| `country` | `country` | ✅ Mapped | 100% |

**Unmapped Source Columns:** None  

---

## 2. Data Quality & Distribution Metrics

- **Unique Invoices:** 36,969 (Multi-item baskets: 91.7%)
- **Unique Customers:** 5,878 (Missing Customer IDs: 0 / 0.00%)
- **Unique Products / SKUs:** 4,631 (Service / postage items: 2,829)
- **Cancellations ('C' prefix):** 0 rows (0.00%)
- **Non-Positive Quantities:** 0 rows (0.00%)
- **Non-Positive Unit Prices:** 0 rows (0.00%)
- **Exact Duplicate Rows:** 0 rows (0.00%)
- **Date Range:** 2009-12-01T07:45:00 to 2011-12-09T12:50:00 (738 days / 24.2 months)

---

## 3. Analytical Workload Suitability Assessments

| Analytical Workload | Status | Assessment Summary |
| :--- | :--- | :--- |
| **Preprocessing And Data Quality** | Supported | Fully supported: Dataset contains complete canonical retail identifiers, timestamps, and measures for standard 11-step cleaning. |
| **Exploratory Data Analysis** | Supported | Supported: Can compute distributions, missingness patterns, descriptive statistics, and univariate/bivariate breakdowns. |
| **Product Frequency And Sales** | Supported | Supported: Can evaluate top products by revenue, unit volume, and transaction frequency using 'stock_code'. |
| **Customer Rfm Segmentation** | Supported | Supported: Full RFM segmentation possible across unique customers. |
| **Repeat Purchase Prediction** | Supported | Supported: Sufficient historical date span (738 days) to train ML classifiers without data leakage. |
| **Market Basket Analysis Apriori** | Supported | Supported: 91.7% of transactions contain multiple items. Suitable for frequent itemset mining and association rules (Support, Confidence, Lift). |
| **Star Schema Warehousing** | Supported | Supported: Full star-schema warehouse can be implemented (dim_date, dim_product, dim_customer, dim_geography, and fact_sales). |
| **Olap Multidimensional Analysis** | Supported | Supported: Multi-dimensional roll-up, drill-down, slice, dice, and pivot operations supported across Date, Product, Customer, and Geography. |

### Key Analytical Risks & Leakage Guardrails

- **Repeat Purchase Prediction:**
  - ⚠️ LEAKAGE RISK: Look-ahead temporal data leakage if features incorporate future transaction observations.