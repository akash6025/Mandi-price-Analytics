# Mandi Price Analytics (`mandi-price-analytics`)

**Agri-Commodity Price Seasonality & Supply-Shock Analysis** for Maharashtra mandis (**Onion, Tomato, and Soybean**) using **Python**, **PostgreSQL**, and **Power BI**.

---

## Project Overview

Wholesale agricultural markets (APMC mandis) experience sharp price swings driven by seasonal harvests, monsoon variability, storage bottlenecks, and grading inconsistencies. This end-to-end analytics project ingests daily Agmarknet / `data.gov.in` mandi price records, audits and cleans data anomalies, loads a normalized Star Schema into PostgreSQL, computes analytical KPIs via SQL window functions, and visualizes actionable insights in a 3-page Power BI dashboard.

## Core Business Questions

1. **Seasonality & Selling Windows:** How strongly do wholesale modal prices drop during peak arrival/harvest months, and which months consistently offer the best selling window (**Seasonality Index**)?
2. **Volatility & Supply Shocks:** Which districts experience the highest **30-day rolling price volatility**, widest **min-to-max price spread %**, and sharpest **supply-shock days**, indicating storage, grading, or transport bottlenecks?

## Tech Stack

| Layer | Tools |
| :--- | :--- |
| **Data Engineering & QA** | Python 3.11+, `pandas`, `numpy`, `pytest` |
| **Database & Analytics** | PostgreSQL (`mandi_analytics`), `SQLAlchemy`, `psycopg2-binary`, CTEs & Window Functions |
| **Configuration** | `python-dotenv` (`.env` credential management) |
| **Business Intelligence** | Power BI Desktop (Star Schema, DAX measures, 3-page interactive report) |

## Repository Structure

```text
mandi-price-analytics/
├── data/
│   ├── raw/                  # Raw Agmarknet / Kaggle CSVs (git-ignored)
│   └── processed/            # Audit report JSON & clean Star Schema CSVs (CSVs git-ignored)
├── notebooks/                # Interactive visual EDA notebooks (.ipynb)
├── python/                   # Data quality audit, cleaning/enrichment, and DB loader scripts
├── sql/                      # PostgreSQL Star Schema DDL, KPI views, and business queries
├── powerbi/                  # DAX measures reference, dashboard spec, and .pbix workbook
├── assets/                   # Exported dashboard screenshots and architecture visuals
├── tests/                    # Automated pytest unit tests with synthetic fixtures
├── .env.example              # Template for PostgreSQL connection variables
├── .gitignore                # Git hygiene rules for secrets, raw data, and venv
├── requirements.txt          # Python package dependencies
└── README.md                 # Project documentation
```

## Local Setup (Windows PowerShell)

1. **Create and activate a virtual environment:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
2. **Install dependencies:**
   ```powershell
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```
3. **Configure environment variables:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Update `.env` with your local PostgreSQL credentials.

## Implementation Roadmap

- **Phase 1:** Project scaffolding, `.gitignore`, `.env.example`, `requirements.txt`, and `README.md` skeleton
- **Phase 2:** Data Quality Audit (`python/01_data_quality_audit.py`) & unit tests (`tests/test_audit.py`)
- **Phase 3:** Data Cleaning, APMC Name Standardization & Star Schema Export (`python/02_clean_and_enrich.py`) & unit tests (`tests/test_cleaning.py`)
- **Phase 4:** PostgreSQL Star Schema (`sql/01_schema.sql`) & Idempotent Bulk Loader (`python/03_load_to_postgres.py`)
- **Phase 5:** Analytical SQL Views (`sql/02_kpi_views.sql`) & Business Queries (`sql/03_business_queries.sql`)
- **Phase 6:** Power BI Data Model, DAX Measures & 3-Page Dashboard Guide (`powerbi/`)
- **Phase 7:** Final Portfolio Documentation, Executive Decision Memo & Dashboard Showcase
