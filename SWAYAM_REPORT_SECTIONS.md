# Swayam's Report Contributions

Draft text for Swayam-owned report sections and shared sections. Update shared
sections with the team's final database, modeling, and integration decisions.

## 6. Proposed System (Shared)

The proposed Smart Retail Intelligence system converts retail interaction data
into operational summaries and customer insights. Clean session-level and
event-level CSV datasets are used as the current data source. A preprocessing
utility validates session identifiers and dates, removes duplicate rows,
normalizes column names, handles missing and invalid metric values, caps
extreme values for selected numeric measures, and stores categorical encoding
mappings for reproducibility.

A FastAPI service exposes KPI, filter metadata, sales aggregation, product
co-engagement, customer segmentation, and repeat-session prediction endpoints.
A responsive React dashboard consumes these endpoints and presents summary
metrics, date/region/category filters, sales breakdowns, product interaction
patterns, customer segments, and prediction results. The API keeps data
aggregation and model inference on the server rather than embedding analytics
logic in the browser.

The current implementation reads the cleaned CSV files directly. Integration
with the team's PostgreSQL star schema should replace this data-access layer
once the warehouse and its agreed schema are available.

## 8. Data Preprocessing (Shared)

The session preprocessing utility reads `retail_sessions_clean.csv` and writes
a separate preprocessed dataset so the source file remains unchanged. It
standardizes column names, removes exact duplicate rows, rejects rows without
a session or user identifier, parses the available session date, and excludes
records with invalid dates. Known non-negative count, duration, and price
measures are converted to numeric values; negative or missing values are
treated as missing and imputed with the column median. Missing categorical
values are represented as `Unknown`.

For selected duration and price measures, the utility caps values at the
1.5-interquartile-range fences. It encodes available channel, device, region,
traffic-source, and top-category fields into integer columns while retaining
the original values. The sorted value-to-integer dictionaries are persisted
to a JSON mapping file so the encoding is deterministic and can be interpreted
by downstream consumers.

On the current dataset, the utility processed 18,000 sessions and generated
`retail_sessions_preprocessed.csv` and `retail_category_mappings.json`. The
current dataset contained no exact duplicate rows or invalid session dates.

## 14. System Architecture (Shared)

The current demonstrator follows a three-layer flow:

1. **Data layer:** cleaned event and session CSV files. Purchase events supply
   item prices for revenue calculations; session records supply customer,
   region, category, and activity features.
2. **Service layer:** FastAPI loads and validates the expected data schema,
   computes KPI and OLAP aggregations, derives same-session product
   co-engagement rules, fits customer segments, and serves repeat-session
   predictions.
3. **Presentation layer:** the React dashboard requests API data and displays
   KPIs, sales filters and visual comparisons, co-engagement results, customer
   segments, and prediction outcomes.

The dashboard is served from the backend root URL. API documentation remains
available separately at `/docs`. PostgreSQL warehouse access is a planned
integration point and is not represented as implemented in this CSV-backed
version.

## 15. Technology Stack

- **Backend/API:** Python, FastAPI, Pydantic, and Uvicorn.
- **Data processing:** pandas and NumPy.
- **Customer analysis:** scikit-learn preprocessing, K-Means clustering, and
  logistic regression.
- **Frontend:** React 18 loaded through a CDN, JSX transformed in-browser with
  Babel Standalone, and responsive CSS.
- **Current persistence/input:** cleaned CSV datasets and a JSON categorical
  mapping artifact.
- **Development runtime:** Python 3.11.

## 16. Database and API Design (Swayam's API Contribution)

The API returns JSON payloads and provides the following endpoints:

| Endpoint | Purpose |
|---|---|
| `GET /api/kpis` | Purchase-event revenue, purchase-session average order value, session/customer counts, and returning-customer rate. |
| `GET /api/filters` | Valid region/category values and the available date range. |
| `GET /api/olap/analytics` | Purchase revenue and order counts by category (`rollup`), date (`drilldown`), or region and category (`dice`). Supports region, category, and date filters. |
| `GET /api/mining/rules` | Same-session product co-engagement rules with support, confidence, and lift thresholds. These indicate product interactions and are not presented as confirmed joint purchases. |
| `GET /api/ml/clusters` | K-Means segments computed from customer recency, session frequency, and purchase spend. |
| `POST /api/ml/predict-repeat` | Logistic-regression estimate based on historical session sequences and customer activity fields. |

Revenue is derived from event rows whose action is `purchase`; it is not
estimated from average or maximum viewed prices. The repeat-customer KPI
counts customers with multiple sessions. The prediction target is whether a
customer has a later session during the observed dataset period. These
definitions are returned or reflected in the API/UI to avoid implying
unsupported sales or prediction semantics.

## 17. Frontend Design

The dashboard is a responsive, single-page React interface organized into
Overview, Sales Explorer, Product Pairings, and Customer Insights. The overview
shows data-derived revenue, session, order-value, and returning-customer
metrics. The sales view obtains valid filter choices from the API and supports
category, daily, and region-by-category breakdowns with date, region, and
category filters. Category totals are also shown as a bar comparison.

Product pairings are labeled as products explored together because the source
records session interactions and do not establish that every pair was
purchased together. Customer Insights shows data-derived K-Means groups and a
repeat-session estimate form. API failures and empty result sets are shown
explicitly rather than being represented as successful zero-valued results.
The dashboard is available at the backend root URL; `/docs` is the API
reference, not the dashboard.

## 18. Testing and Validation Plan (Shared)

The following focused checks were run against the local implementation:

- Python syntax compilation for the API and preprocessing utility.
- Pylance diagnostics for both Python modules and editor diagnostics for the
  dashboard file.
- Preprocessing execution against the current session dataset, checking the
  18,000-row output and the expected encoded columns.
- Direct API function checks for KPI totals, valid filter options, roll-up,
  drill-down, dice, product co-engagement, K-Means segments, and a bounded
  prediction probability.
- Browser requests to the KPI, filters, all three OLAP operations, product
  rules, customer clusters, and prediction endpoints.
- Responsive browser check at a 375-pixel viewport.

The current source data contains 18,000 sessions and 4,203 purchase events.
Sales aggregation results should reconcile to purchase-event revenue and
orders. Product-level co-engagement may produce no rules at the configured
minimum-support threshold of 0.1% of sessions; this is surfaced as an empty
result rather than filled with sample pairings.

Eight automated `unittest` checks cover the preprocessing behavior, data
schema handling, sales reconciliation, OLAP dimensions and filters, support
thresholds, clustering, and prediction output. Before final submission, repeat
these checks after PostgreSQL integration and include model evaluation metrics
from the classification owner's validated holdout methodology.
