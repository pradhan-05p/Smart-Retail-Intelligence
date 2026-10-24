# Smart Retail Intelligence Engine

> An End-to-End Data Warehouse and Data Mining Platform for Retail Analytics, Multi-Dimensional OLAP, and Customer Intelligence.

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-14+-336791.svg)](https://www.postgresql.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg)](https://fastapi.tiangolo.com/)
[![Three.js](https://img.shields.io/badge/Three.js-r128-black.svg)](https://threejs.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 📌 Project Overview

The **Smart Retail Intelligence Engine** is a high-performance, modular platform designed to transform raw transactional logs into actionable commercial intelligence. While benchmarked against the multi-year UCI Online Retail II dataset (1,067,371 records across 2009–2011), the underlying architecture is **dataset-agnostic** and dynamically processes any standard retail transaction file or generic tabular dataset.

The system handles automated extraction, schema mapping, reproducible 11-step cleaning, star-schema dimensional modeling (Supabase PostgreSQL / local PostgreSQL), SQL and in-memory multidimensional OLAP operations (Roll-up, Drill-down, Slice, Dice, Pivot), Apriori Market Basket Analysis, RFM K-Means customer segmentation, and 30-day repeat-purchase predictive ML. All capabilities are served via a unified FastAPI backend and rendered through an interactive emerald-themed dashboard featuring a WebGL **Interactive 3D OLAP Cube Visualizer** and a **Data Quality & Preprocessing Audit** comparison module.

---

## 🚀 Key Features

- **Automated Data Cleaning & Validation**: 
  - Standardizes raw invoices, removes cancellations (e.g., invoices prefixed with `C`), excludes non-positive quantities/prices, and eliminates exact duplicates.
  - Non-destructive IQR outlier profiling: authentic high-volume wholesale transactions are preserved rather than silently discarded.
- **Data Quality & Preprocessing Audit**:
  - Dedicated audit dashboard providing transparent Before vs. After reconciliation (records, columns, nulls, duplicates, invalid entries, unique customers/SKUs, date range).
  - Step-by-step 11-stage transformation pipeline audit log and data quality improvement metrics.
- **Star-Schema Dimensional Warehouse**:
  - Implements a centralized fact table (`fact_sales`) surrounded by 4 core dimension tables: `dim_date`, `dim_product`, `dim_customer`, and `dim_geography`.
  - Idempotent bulk ETL with surrogate keys and fallback for local in-memory operation without cloud dependencies.
- **Multidimensional OLAP Engine & Interactive 3D Cube**:
  - High-performance analytical operations: `ROLLUP`, `DRILLDOWN`, `SLICE`, `DICE`, and genuine two-dimensional cross-tabulation `PIVOT`.
  - Interactive WebGL 3D Voxel Cube (Three.js r128 + OrbitControls) with axis permutation, raycasting hover tooltips, empty-cell detection, and GPU resource disposal.
- **Market Basket Analysis (Data Mining)**:
  - Discovers high-affinity product bundles using the **Apriori Algorithm** (`mlxtend`), filtering by user-specified Support, Confidence, and Lift without threshold modification.
  - Interactive companion product recommendation search.
- **Customer Intelligence & Predictive Analytics**:
  - **RFM Segmentation**: Log-transformed, standardized $K$-Means clustering ($k=4$) with deterministic archetype mapping and strict recency guardrails (lapsed accounts cannot be classified as "Champions").
  - **Repeat-Purchase Classification**: Supervised modeling (Logistic Regression & Random Forest) evaluating customer re-engagement probability over a 30-day temporal observation window without lookahead leakage.
- **Self-Contained Dashboard**:
  - Served directly by FastAPI with zero Node.js build dependencies, featuring responsive tabs, Chart.js visualizations, and an emerald-green theme.

---

## 🏗️ Architecture & Technology Stack

```text
┌─────────────────────────────────────────────────────────────┐
│                      Raw Retail Data                        │
│             (CSV, Excel, or Transaction Streams)            │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│          Universal Ingestion & Preprocessing Pipeline       │
│    (ColumnRoleDetector, SuitabilityEvaluator, Cleaner)      │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│          PostgreSQL Relational Warehouse (Star Schema)      │
│  dim_date | dim_product | dim_customer | dim_geography      │
│                     fact_sales (Grain: line item)           │
└───────────────┬─────────────────────────────┬───────────────┘
                │                             │
                ▼                             ▼
┌──────────────────────────────┐ ┌────────────────────────────┐
│      SQL & In-Memory OLAP    │ │ Machine Learning Pipeline  │
│  (Rollup, Slice, Dice, Pivot)│ │ (Apriori, K-Means, RF/LR)  │
└───────────────┬──────────────┘ └────────────┬───────────────┘
                │                             │
                └──────────────┬──────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                FastAPI Backend (REST API Service)           │
│     Pydantic validation, dataset registry, JSON schemas     │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│          Interactive Emerald Dashboard & 3D WebGL           │
│    Vanilla HTML5/CSS3/JS, Chart.js, Three.js OrbitControls  │
└─────────────────────────────────────────────────────────────┘
```

| Layer | Technologies |
| :--- | :--- |
| **Storage & Warehouse** | PostgreSQL 14+, Supabase Cloud PostgreSQL, Dimensional Star Schema |
| **ETL & Data Processing** | Python 3.10+, Pandas, NumPy, OpenPyXL |
| **Data Mining & ML** | Scikit-learn, MLxtend (Apriori), SciPy |
| **Backend & API** | FastAPI, Uvicorn, Pydantic v2 |
| **Frontend & 3D Visualization** | HTML5, Vanilla CSS3 (Custom Design System), JavaScript ES6+, Three.js r128, Chart.js |

---

## 🗄️ Database Design (Star Schema)

The analytical data warehouse models each cleaned transaction line item at the fact table grain:

```text
          ┌──────────────┐             ┌───────────────┐
          │   dim_date   │             │  dim_product  │
          ├──────────────┤             ├───────────────┤
          │ PK date_key  │             │ PK product_key│
          │    full_date │             │    stock_code │
          │    day/month │             │    description│
          │    quarter   │             └───────┬───────┘
          │    year      │                     │
          └───────┬──────┘                     │
                  │        1          *        │
                  └─────────►┌───────────────┐◄┘
                             │  fact_sales   │
                             ├───────────────┤
                             │ PK sales_key  │
                             │ FK date_key   │
                             │ FK product_key│
                             │ FK cust_key   │
                             │ FK geog_key   │
                             │    quantity   │
                             │    unit_price │
                             │    total_rev  │
                  ┌─────────►└───────────────┘◄┐
                  │        *                   │
                  │ 1                         1│
          ┌───────┴──────┐             ┌───────┴───────┐
          │ dim_customer │             │ dim_geography │
          ├──────────────┤             ├───────────────┤
          │ PK cust_key  │             │ PK geog_key   │
          │    cust_id   │             │    country    │
          └──────────────┘             └───────────────┘
```

---

## 📈 Benchmark Results (Online Retail II Baseline)

- **Total Ingested Records**: 1,067,371 rows across Year 2009–2010 and 2010–2011.
- **Cleaned Line Items**: 779,425 verified transactions (73.02% retention rate; 287,946 bad price/negative quantity/exact duplicate rows pruned).
- **Total Validated Sales Revenue**: £17,374,804.27 across 36,969 invoices and 5,878 customers.
- **Average Order Value (AOV)**: £469.98 (reconciled as Total Revenue / Total Distinct Orders).
- **Top Product by Revenue**: `REGENCY CAKESTAND 3 TIER` (£277,656.25).
- **Market Basket Mining**: 57 high-lift association rules (e.g., SKU `22746` $\rightarrow$ SKU `22745` with 83.04% confidence and Lift 50.54).
- **Customer Segmentation ($k=4$)**:
  - `Champions`: High-value recent buyers with high frequency and spend.
  - `Loyal Customers`: Steady buyers with moderate-to-high frequency.
  - `At Risk`: Historically high spenders with lapsed recency (> 180 days).
  - `Hibernating`: Long-inactive accounts with low order count and lifetime spend.
- **Repeat-Purchase ML (30-day window)**:
  - Baseline Majority Accuracy: 0.808
  - Logistic Regression ROC-AUC: 0.788
  - Random Forest ROC-AUC: 0.773

---

## 🛠️ Installation & Setup

### 1. Prerequisites
- **Python 3.10+** (64-bit recommended)
- **Git**
- Optional: Supabase Account or local PostgreSQL instance (not required for in-memory / local mode)

### 2. Clone the Repository
```bash
git clone https://github.com/pradhan-05p/Smart-Retail-Intelligence.git
cd Smart-Retail-Intelligence
```

### 3. Create Virtual Environment & Install Dependencies
```bash
python -m venv venv

# On Windows (PowerShell):
.\venv\Scripts\Activate.ps1

# On Linux / macOS:
source venv/bin/activate

# Install required packages
pip install -r requirements.txt
```

### 4. Configure Environment
Copy `.env.example` to `.env` (optional for local in-memory operation):
```bash
cp .env.example .env
```

### 5. Launch Application
```bash
uvicorn src.app.main:app --reload --port 8000
```
Open your browser at:
- **Interactive Analytics Dashboard**: [http://localhost:8000/](http://localhost:8000/)
- **Swagger / OpenAPI Documentation**: [http://localhost:8000/docs](http://localhost:8000/docs)
- **ReDoc Interactive Reference**: [http://localhost:8000/redoc](http://localhost:8000/redoc)

---

## 🧪 Automated Testing

Execute the automated pytest suite across all modules:

```bash
# Run full test suite
pytest

# Run with concise summary
pytest -q

# Run specific module suites
pytest tests/test_phase9_10_olap.py -q
pytest tests/test_phase2_preprocessing.py -q
pytest tests/test_universal_pipeline.py -q
```

**Verified Test Results:**
- **Passed**: 79 tests
- **Failed**: 0
- **Pass Rate**: 100%

---

## 👥 Project Team

**Kalinga Institute of Industrial Technology (KIIT Deemed to be University)**  
*School of Computer Engineering — Section DMDW 06, Group 2*

| Roll No. | Contributor Name |
| :--- | :--- |
| **24051820** | Swayam Mohapatra |
| **24052066** | Aryan Kumar Samanta |
| **24052125** | Aadya Kumari |
| **24052160** | Prateek Pradhan |
| **24052163** | Priya Ranjan |
| **24052184** | Soumili Dutta |

**Faculty Mentor:** Dr. Chittaranjan Pradhan

---

## 📜 License

This project is licensed under the [MIT License](LICENSE).