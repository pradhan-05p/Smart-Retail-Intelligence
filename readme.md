# Smart Retail Intelligence Engine

> An End-to-End Data Warehouse and Data Mining Platform for Retail Analytics, Multi-Dimensional OLAP, and Customer Intelligence.

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-14+-336791.svg)](https://www.postgresql.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100+-009688.svg)](https://fastapi.tiangolo.com/)
[![Next.js](https://img.shields.io/badge/Next.js-14+-black.svg)](https://nextjs.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## 📌 Project Overview

The **Smart Retail Intelligence Engine** is a scalable, modular platform designed to transform raw transactional logs into actionable business intelligence. While demonstrated and benchmarked using the UCI Online Retail II dataset, the underlying architecture is **dataset-agnostic** and can process any standard retail transaction dataset that matches the schema requirements.

The system handles everything from automated extraction, validation, and star-schema dimensional modeling to SQL-driven OLAP cubes, association rule mining (Apriori), RFM customer segmentation (K-Means), and 30-day repeat-purchase predictive modeling. Aggregated results are exposed via FastAPI endpoints and rendered through an interactive Next.js analytics dashboard.

---

## 🚀 Key Features

- **Automated Data Cleaning & Validation**: 
  - Standardizes raw invoices, removes cancellations (e.g., invoices prefixed with `C`), excludes non-positive quantities/prices, and eliminates exact duplicates.
  - Retains authentic high-volume wholesale transactions without discarding statistical outliers.
- **Star-Schema Dimensional Warehouse**:
  - Implements a centralized fact table (`fact_sales`) surrounded by 4 core dimension tables: `dim_date`, `dim_product`, `dim_customer`, and `dim_geography`.
  - Stored in PostgreSQL with surrogate primary keys and `NUMERIC` types to avoid floating-point drift.
- **Multidimensional OLAP Engine**:
  - Advanced analytical queries executing `ROLLUP`, `CUBE`, `GROUPING SETS`, `SLICE`, `DICE`, and `PIVOT` directly in the database layer.
- **Market Basket Analysis (Data Mining)**:
  - Discovers high-affinity co-purchases using the **Apriori Algorithm** (`mlxtend`), filtering by Support, Confidence, and Lift.
- **Customer Intelligence & Predictive Analytics**:
  - **RFM Segmentation**: Customer categorization via log-scaled $K$-Means clustering ($k=4$).
  - **Repeat-Purchase Classification**: Supervised modeling (Logistic Regression & Random Forest) evaluating the probability of customer re-engagement within a 30-day forward window.
- **Interactive Web Interface**:
  - Next.js (App Router) + Tailwind CSS dashboard with optional 3D OLAP Cube dimension exploration powered by Three.js / React Three Fiber.

---

## 🏗️ Architecture & Technology Stack

```
┌─────────────────────────────────────────────────────────────┐
│                      Raw Retail Data                        │
│             (CSV, Excel, or Transaction Streams)            │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│             Data Preprocessing & Validation Pipeline        │
│          (Pandas, NumPy — 11-step reproducible ETL)         │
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
│      SQL OLAP Analytics      │ │ Machine Learning Pipeline  │
│ (Rollup, Cube, Slice, Dice)  │ │ (Apriori, K-Means, RF/LR)  │
└───────────────┬──────────────┘ └────────────┬───────────────┘
                │                             │
                └──────────────┬──────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                FastAPI Backend (REST API Service)           │
│             Data serialization, caching, Pydantic schemas   │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│                 Next.js + Tailwind CSS UI                   │
│        Interactive KPIs, Visualizations & 3D OLAP Cube      │
└─────────────────────────────────────────────────────────────┘
```

| Layer | Technologies |
| :--- | :--- |
| **Storage & Warehouse** | PostgreSQL, Dimensional SQL |
| **ETL & Data Processing** | Python 3.10+, Pandas, NumPy, Jupyter Notebook |
| **Data Mining & ML** | Scikit-learn, MLxtend, Matplotlib, Seaborn |
| **Backend & API** | FastAPI, Uvicorn, Pydantic |
| **Frontend & Visualization** | Next.js (React 18), Tailwind CSS, Three.js, React Three Fiber |

---

## 🗄️ Database Design (Star Schema)

The analytical data warehouse models each cleaned transaction line item at the fact table grain:

```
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
                             │ FK customer_key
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

## 📊 Dataset Requirements

While initialized and tested on the **Online Retail II** dataset (1,067,371 raw records $\rightarrow$ 779,425 validated lines), this platform runs on any arbitrary transactional retail dataset provided the input matches or maps to the following standard schema:

| Expected Field | Type | Description | Cleaning / Validation Rule |
| :--- | :--- | :--- | :--- |
| `InvoiceNo` | String | Unique transaction identifier | Leading 'C' denotes cancellations (removed) |
| `StockCode` | String | Product or SKU code | Preserved as string (supports alphanumerics) |
| `Description` | String | Product label/description | Canonical description resolved per SKU |
| `Quantity` | Integer | Units purchased | Enforced to be $> 0$ |
| `InvoiceDate` | Timestamp | Date and time of purchase | Parsed to ISO-8601; extracts date dimensions |
| `UnitPrice` | Float/Numeric| Price per single unit | Enforced to be $> 0.00$ |
| `CustomerID` | String | Unique customer identifier | Cannot be null (required for customer analytics)|
| `Country` | String | Transaction country | Standardized country strings |

---

## 📈 Benchmark Results (Online Retail II Baseline)

- **Total Validated Sales Revenue**: £17,374,804.27 across 36,969 invoices and 5,878 customers.
- **Seasonality**: Peak revenue observed in Q4 (October and November), driven by holiday stocking cycles.
- **Top Product by Revenue**: `REGENCY CAKESTAND 3 TIER` (£277,656.25).
- **Top Product by Quantity**: `WORLD WAR 2 GLIDERS ASSTD DESIGNS` (105,185 units).
- **Market Basket Mining**: Produced 57 unique product pairs with Lift up to $50.54$ (e.g., SKU `22746` $\rightarrow$ SKU `22745` with $83.04\%$ confidence).
- **Customer Clustering ($k=4$)**:
  - `C0`: Recent moderate-value buyers ($21.49\%$)
  - `C1`: Recent high-value frequent wholesale buyers ($20.39\%$)
  - `C2`: Less-recent moderate spenders ($24.74\%$)
  - `C3`: Long-inactive low-spend accounts ($33.38\%$)
- **Repeat-Purchase Classification (30-day window)**:
  - Baseline Majority Accuracy: $0.808$
  - Logistic Regression ROC-AUC: $0.788$ (Recall: $0.637$)
  - Random Forest ROC-AUC: $0.773$ (Precision: $0.534$)

---

## 🛠️ Installation & Setup

### 1. Prerequisites
- **Python 3.10+**
- **PostgreSQL 14+**
- **Node.js 18+** & **npm / pnpm**

### 2. Clone the Repository
```bash
git clone https://github.com/YOUR-USERNAME/smart-retail-intelligence.git
cd smart-retail-intelligence
```

### 3. Database Configuration
Create a database in PostgreSQL:
```sql
CREATE DATABASE retail_dw;
```
Configure your connection string inside a `.env` file in the root backend directory:
```env
DATABASE_URL=postgresql://postgres:yourpassword@localhost:5432/retail_dw
```

### 4. Backend Setup & ETL Execution
```bash
cd backend
python -m venv venv
# On Windows: venv\Scripts\activate
# On Linux/macOS: source venv/bin/activate

pip install -r requirements.txt

# Run the cleaning, validation, and warehouse loading scripts
python scripts/run_etl.py --input-file data/your_retail_data.csv

# Start the FastAPI service
uvicorn app.main:app --reload --port 8000
```
API documentation will be accessible at: `http://localhost:8000/docs`

### 5. Frontend Dashboard Setup
```bash
cd ../frontend
npm install
npm run dev
```
Open your browser at: `http://localhost:3000`

---

## 🤝 Contributing Guidelines

We welcome contributions from friends and the open-source community!

1. **Fork the Repository** or create a feature branch directly if you are a collaborator:
   ```bash
   git checkout -b feature/your-feature-name
   ```
2. **Commit your changes**:
   ```bash
   git commit -m "feat: implement dynamic category mapping"
   ```
3. **Push to the branch**:
   ```bash
   git push origin feature/your-feature-name
   ```
4. **Open a Pull Request (PR)** detailing the changes made, tests performed, and any impact on database schemas.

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