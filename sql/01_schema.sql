-- =============================================================================
-- Mandi Price Analytics — PostgreSQL Star Schema DDL
-- Database : mandi_analytics
-- Tables   : dim_date, dim_market, dim_commodity, fact_mandi_prices
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Dimension: Date (continuous daily spine with Indian crop seasons)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_date (
    date_key        INTEGER         PRIMARY KEY,          -- YYYYMMDD surrogate key
    price_date      DATE            NOT NULL UNIQUE,
    year            SMALLINT        NOT NULL,
    quarter         SMALLINT        NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    month_num       SMALLINT        NOT NULL CHECK (month_num BETWEEN 1 AND 12),
    month_name      VARCHAR(12)     NOT NULL,
    month_short     CHAR(3)         NOT NULL,
    year_month      CHAR(7)         NOT NULL,             -- YYYY-MM
    week_of_year    SMALLINT        NOT NULL CHECK (week_of_year BETWEEN 1 AND 53),
    day_of_month    SMALLINT        NOT NULL CHECK (day_of_month BETWEEN 1 AND 31),
    day_of_week     SMALLINT        NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),
    day_name        VARCHAR(12)     NOT NULL,
    is_weekend      BOOLEAN         NOT NULL,
    crop_season     VARCHAR(10)     NOT NULL CHECK (crop_season IN ('Kharif', 'Rabi', 'Zaid'))
);

-- -----------------------------------------------------------------------------
-- 2. Dimension: Market (standardized APMC markets & districts)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_market (
    market_id       INTEGER         PRIMARY KEY,
    market_name     VARCHAR(150)    NOT NULL,
    district        VARCHAR(100)    NOT NULL,
    state           VARCHAR(100)    NOT NULL,
    market_key      VARCHAR(150)    NOT NULL,
    CONSTRAINT uq_dim_market UNIQUE (state, district, market_name)
);

CREATE INDEX IF NOT EXISTS idx_dim_market_district
    ON dim_market (state, district);

-- -----------------------------------------------------------------------------
-- 3. Dimension: Commodity (crop, variety, and grade)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dim_commodity (
    commodity_id    INTEGER         PRIMARY KEY,
    commodity       VARCHAR(100)    NOT NULL,
    variety         VARCHAR(100)    NOT NULL,
    grade           VARCHAR(50)     NOT NULL,
    CONSTRAINT uq_dim_commodity UNIQUE (commodity, variety, grade)
);

CREATE INDEX IF NOT EXISTS idx_dim_commodity_name
    ON dim_commodity (commodity);

-- -----------------------------------------------------------------------------
-- 4. Fact: Daily Mandi Wholesale Prices
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fact_mandi_prices (
    fact_id                 BIGINT          PRIMARY KEY,
    date_key                INTEGER         NOT NULL REFERENCES dim_date (date_key),
    price_date              DATE            NOT NULL,
    market_id               INTEGER         NOT NULL REFERENCES dim_market (market_id),
    commodity_id            INTEGER         NOT NULL REFERENCES dim_commodity (commodity_id),
    min_price               NUMERIC(12, 2)  NOT NULL CHECK (min_price > 0),
    max_price               NUMERIC(12, 2)  NOT NULL CHECK (max_price > 0),
    modal_price             NUMERIC(12, 2)  NOT NULL CHECK (modal_price > 0),
    price_spread_abs        NUMERIC(12, 2)  NOT NULL CHECK (price_spread_abs >= 0),
    price_spread_pct        NUMERIC(10, 2)  NOT NULL CHECK (price_spread_pct >= 0),
    arrival_tonnes          NUMERIC(12, 2)  NULL CHECK (arrival_tonnes IS NULL OR arrival_tonnes >= 0),
    is_modal_out_of_range   BOOLEAN         NOT NULL DEFAULT FALSE,
    crop_season             VARCHAR(10)     NOT NULL CHECK (crop_season IN ('Kharif', 'Rabi', 'Zaid')),
    CONSTRAINT chk_min_le_max CHECK (min_price <= max_price)
);

-- Composite index required for time-series, seasonality, and volatility queries
CREATE INDEX IF NOT EXISTS idx_fact_date_market_commodity
    ON fact_mandi_prices (price_date, market_id, commodity_id);

CREATE INDEX IF NOT EXISTS idx_fact_date_key
    ON fact_mandi_prices (date_key);

CREATE INDEX IF NOT EXISTS idx_fact_commodity_date
    ON fact_mandi_prices (commodity_id, price_date);

CREATE INDEX IF NOT EXISTS idx_fact_market_date
    ON fact_mandi_prices (market_id, price_date);
