# Retail Dataset Profiling & Analytical Suitability Assessment

**File:** `uploaded_retail.csv` (551.00 B)  
**Total Records Profiled:** 6 rows | **Total Columns:** 8  
**Excel Sheets:** N/A (CSV)  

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

- **Unique Invoices:** 3 (Multi-item baskets: 66.7%)
- **Unique Customers:** 2 (Missing Customer IDs: 1 / 16.67%)
- **Unique Products / SKUs:** 5 (Service / postage items: 1)
- **Cancellations ('C' prefix):** 1 rows (16.67%)
- **Non-Positive Quantities:** 3 rows (50.00%)
- **Non-Positive Unit Prices:** 1 rows (16.67%)
- **Exact Duplicate Rows:** 0 rows (0.00%)
- **Date Range:** 2010-12-01T08:26:00 to 2010-12-01T08:34:00 (0 days / 0.0 months)

---

## 3. Analytical Workload Suitability Assessments

| Analytical Workload | Status | Assessment Summary |
| :--- | :--- | :--- |
| **Preprocessing And Data Quality** | Supported | Fully supported: Dataset contains complete canonical retail identifiers, timestamps, and measures for standard 11-step cleaning. |
| **Exploratory Data Analysis** | Supported | Supported: Can compute distributions, missingness patterns, descriptive statistics, and univariate/bivariate breakdowns. |
| **Product Frequency And Sales** | Supported | Supported: Can evaluate top products by revenue, unit volume, and transaction frequency using 'StockCode'. |
| **Customer Rfm Segmentation** | Supported | Supported: Full RFM segmentation possible across unique customers. |
| **Repeat Purchase Prediction** | Not supported | Not supported: Date span is only 0 days. Minimum 60-90 days required to construct a 30-day forward prediction window without temporal leakage. |
| **Market Basket Analysis Apriori** | Supported | Supported: 66.7% of transactions contain multiple items. Suitable for frequent itemset mining and association rules (Support, Confidence, Lift). |
| **Star Schema Warehousing** | Supported | Supported: Full star-schema warehouse can be implemented (dim_date, dim_product, dim_customer, dim_geography, and fact_sales). |
| **Olap Multidimensional Analysis** | Supported | Supported: Multi-dimensional roll-up, drill-down, slice, dice, and pivot operations supported across Date, Product, Customer, and Geography. |

### Key Analytical Risks & Leakage Guardrails

- **Preprocessing And Data Quality:**
  - ⚠️ High proportion of missing customer IDs (16.67%).
- **Repeat Purchase Prediction:**
  - ⚠️ LEAKAGE RISK: Look-ahead temporal data leakage if features incorporate future transaction observations.