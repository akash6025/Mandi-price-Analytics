-- =============================================================================
-- Mandi Price Analytics — Reusable Analytical KPI Views (PostgreSQL)
-- Uses CTEs, Window Functions, and NULL-safe arithmetic.
-- Dependencies: sql/01_schema.sql (dim_date, dim_market, dim_commodity, fact_mandi_prices)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- View 1: Monthly Seasonality Index
-- Formula: (avg_month_modal / overall_annual_avg_modal) * 100
--   > 100 : Stronger wholesale prices (better selling window)
--   < 100 : Weaker wholesale prices (typically peak harvest / high arrivals)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_monthly_seasonality AS
WITH monthly_agg AS (
    SELECT
        dc.commodity,
        dd.month_num,
        dd.month_short,
        dd.month_name,
        dd.crop_season,
        COUNT(*)                                    AS record_count,
        COUNT(DISTINCT f.price_date)                AS trading_days,
        ROUND(AVG(f.modal_price)::NUMERIC, 2)       AS avg_month_modal,
        ROUND(AVG(f.min_price)::NUMERIC, 2)         AS avg_month_min,
        ROUND(AVG(f.max_price)::NUMERIC, 2)         AS avg_month_max,
        ROUND(AVG(f.price_spread_pct)::NUMERIC, 2)  AS avg_month_spread_pct,
        ROUND(AVG(f.arrival_tonnes)::NUMERIC, 2)    AS avg_month_arrival_tonnes
    FROM fact_mandi_prices f
    INNER JOIN dim_date dd
        ON f.date_key = dd.date_key
    INNER JOIN dim_commodity dc
        ON f.commodity_id = dc.commodity_id
    GROUP BY
        dc.commodity,
        dd.month_num,
        dd.month_short,
        dd.month_name,
        dd.crop_season
),
with_baseline AS (
    SELECT
        commodity,
        month_num,
        month_short,
        month_name,
        crop_season,
        record_count,
        trading_days,
        avg_month_modal,
        avg_month_min,
        avg_month_max,
        avg_month_spread_pct,
        avg_month_arrival_tonnes,
        ROUND(
            (AVG(avg_month_modal) OVER (PARTITION BY commodity))::NUMERIC,
            2
        ) AS overall_annual_avg_modal,
        ROUND(
            (
                avg_month_modal
                / NULLIF(AVG(avg_month_modal) OVER (PARTITION BY commodity), 0)
            )::NUMERIC * 100,
            2
        ) AS seasonality_index
    FROM monthly_agg
)
SELECT
    commodity,
    month_num,
    month_short,
    month_name,
    crop_season,
    record_count,
    trading_days,
    avg_month_modal,
    avg_month_min,
    avg_month_max,
    avg_month_spread_pct,
    avg_month_arrival_tonnes,
    overall_annual_avg_modal,
    seasonality_index,
    ROUND((seasonality_index - 100)::NUMERIC, 2) AS pct_diff_from_annual_avg,
    DENSE_RANK() OVER (
        PARTITION BY commodity
        ORDER BY seasonality_index DESC
    ) AS selling_window_rank,
    CASE
        WHEN seasonality_index >= 110 THEN 'Peak Selling Window'
        WHEN seasonality_index >= 100 THEN 'Above Average'
        WHEN seasonality_index >= 90  THEN 'Below Average'
        ELSE 'Harvest Trough'
    END AS selling_window_signal
FROM with_baseline;

-- -----------------------------------------------------------------------------
-- View 2: Rolling 30-Day Volatility & Mean (District × Commodity × Day)
-- Uses ROWS BETWEEN 29 PRECEDING AND CURRENT ROW per (state, district, commodity)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_rolling_30d_volatility AS
WITH daily_district AS (
    SELECT
        f.price_date,
        dd.year,
        dd.month_num,
        dd.year_month,
        dd.crop_season,
        dm.state,
        dm.district,
        dc.commodity,
        COUNT(*)                                    AS market_reports,
        ROUND(AVG(f.modal_price)::NUMERIC, 2)       AS daily_avg_modal_price,
        ROUND(MIN(f.min_price)::NUMERIC, 2)         AS daily_min_price,
        ROUND(MAX(f.max_price)::NUMERIC, 2)         AS daily_max_price,
        ROUND(AVG(f.price_spread_pct)::NUMERIC, 2)  AS daily_avg_spread_pct,
        ROUND(SUM(f.arrival_tonnes)::NUMERIC, 2)    AS daily_total_arrival_tonnes
    FROM fact_mandi_prices f
    INNER JOIN dim_date dd
        ON f.date_key = dd.date_key
    INNER JOIN dim_market dm
        ON f.market_id = dm.market_id
    INNER JOIN dim_commodity dc
        ON f.commodity_id = dc.commodity_id
    GROUP BY
        f.price_date,
        dd.year,
        dd.month_num,
        dd.year_month,
        dd.crop_season,
        dm.state,
        dm.district,
        dc.commodity
)
SELECT
    price_date,
    year,
    month_num,
    year_month,
    crop_season,
    state,
    district,
    commodity,
    market_reports,
    daily_avg_modal_price,
    daily_min_price,
    daily_max_price,
    daily_avg_spread_pct,
    daily_total_arrival_tonnes,
    COUNT(*) OVER w                                             AS rolling_obs_count,
    ROUND((AVG(daily_avg_modal_price) OVER w)::NUMERIC, 2)      AS rolling_30d_mean,
    ROUND((STDDEV_SAMP(daily_avg_modal_price) OVER w)::NUMERIC, 2) AS rolling_30d_stddev,
    ROUND(
        (
            STDDEV_SAMP(daily_avg_modal_price) OVER w
            / NULLIF(AVG(daily_avg_modal_price) OVER w, 0)
        )::NUMERIC * 100,
        2
    ) AS rolling_30d_cv_pct
FROM daily_district
WINDOW w AS (
    PARTITION BY state, district, commodity
    ORDER BY price_date
    ROWS BETWEEN 29 PRECEDING AND CURRENT ROW
);

-- -----------------------------------------------------------------------------
-- View 3: Supply-Shock Days (2-Sigma Deviations from 30-Day Rolling Mean)
-- Flags days where |modal_price - rolling_30d_mean| > 2 * rolling_30d_stddev
-- Requires at least 15 observations in the rolling window to avoid warmup noise.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_supply_shock_days AS
WITH z_scored AS (
    SELECT
        price_date,
        year,
        month_num,
        year_month,
        crop_season,
        state,
        district,
        commodity,
        market_reports,
        daily_avg_modal_price,
        daily_avg_spread_pct,
        daily_total_arrival_tonnes,
        rolling_obs_count,
        rolling_30d_mean,
        rolling_30d_stddev,
        rolling_30d_cv_pct,
        ROUND((daily_avg_modal_price - rolling_30d_mean)::NUMERIC, 2) AS price_deviation_from_30d,
        CASE
            WHEN rolling_obs_count >= 15 AND rolling_30d_stddev > 0 THEN
                ROUND(
                    (
                        (daily_avg_modal_price - rolling_30d_mean)
                        / NULLIF(rolling_30d_stddev, 0)
                    )::NUMERIC,
                    2
                )
            ELSE NULL
        END AS z_score_30d
    FROM vw_rolling_30d_volatility
)
SELECT
    price_date,
    year,
    month_num,
    year_month,
    crop_season,
    state,
    district,
    commodity,
    market_reports,
    daily_avg_modal_price,
    daily_avg_spread_pct,
    daily_total_arrival_tonnes,
    rolling_obs_count,
    rolling_30d_mean,
    rolling_30d_stddev,
    rolling_30d_cv_pct,
    price_deviation_from_30d,
    z_score_30d,
    CASE
        WHEN z_score_30d IS NOT NULL AND ABS(z_score_30d) > 2 THEN TRUE
        ELSE FALSE
    END AS is_supply_shock_day,
    CASE
        WHEN z_score_30d IS NOT NULL AND z_score_30d > 2  THEN 'Price Spike (+2σ)'
        WHEN z_score_30d IS NOT NULL AND z_score_30d < -2 THEN 'Price Crash (-2σ)'
        ELSE 'Normal'
    END AS shock_direction
FROM z_scored;

-- -----------------------------------------------------------------------------
-- View 4: District Spread, Volatility & Arbitrage Rankings
-- Ranks districts per commodity by:
--   1. Average intraday price spread % (storage/grading/transport bottleneck signal)
--   2. Modal price premium vs. state average (arbitrage opportunity signal)
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW vw_district_spread_arbitrage AS
WITH district_facts AS (
    SELECT
        dm.state,
        dm.district,
        dc.commodity,
        COUNT(*)                                    AS total_records,
        COUNT(DISTINCT dm.market_id)                AS active_markets,
        COUNT(DISTINCT f.price_date)                AS observed_days,
        ROUND(AVG(f.modal_price)::NUMERIC, 2)       AS avg_modal_price,
        ROUND(AVG(f.price_spread_abs)::NUMERIC, 2)  AS avg_spread_abs,
        ROUND(AVG(f.price_spread_pct)::NUMERIC, 2)  AS avg_spread_pct,
        ROUND(MAX(f.price_spread_pct)::NUMERIC, 2)  AS max_spread_pct
    FROM fact_mandi_prices f
    INNER JOIN dim_market dm
        ON f.market_id = dm.market_id
    INNER JOIN dim_commodity dc
        ON f.commodity_id = dc.commodity_id
    GROUP BY
        dm.state,
        dm.district,
        dc.commodity
),
shock_summary AS (
    SELECT
        state,
        district,
        commodity,
        ROUND(AVG(rolling_30d_cv_pct)::NUMERIC, 2)                      AS avg_rolling_30d_cv_pct,
        ROUND(AVG(rolling_30d_stddev)::NUMERIC, 2)                      AS avg_rolling_30d_stddev,
        SUM(CASE WHEN is_supply_shock_day THEN 1 ELSE 0 END)            AS supply_shock_days,
        SUM(CASE WHEN shock_direction = 'Price Spike (+2σ)' THEN 1 ELSE 0 END) AS spike_days,
        SUM(CASE WHEN shock_direction = 'Price Crash (-2σ)' THEN 1 ELSE 0 END) AS crash_days
    FROM vw_supply_shock_days
    GROUP BY
        state,
        district,
        commodity
),
combined AS (
    SELECT
        df.state,
        df.district,
        df.commodity,
        df.total_records,
        df.active_markets,
        df.observed_days,
        df.avg_modal_price,
        ROUND(
            (AVG(df.avg_modal_price) OVER (PARTITION BY df.state, df.commodity))::NUMERIC,
            2
        ) AS state_avg_modal_price,
        df.avg_spread_abs,
        df.avg_spread_pct,
        df.max_spread_pct,
        COALESCE(ss.avg_rolling_30d_cv_pct, 0)  AS avg_rolling_30d_cv_pct,
        COALESCE(ss.avg_rolling_30d_stddev, 0)  AS avg_rolling_30d_stddev,
        COALESCE(ss.supply_shock_days, 0)       AS supply_shock_days,
        COALESCE(ss.spike_days, 0)              AS spike_days,
        COALESCE(ss.crash_days, 0)              AS crash_days
    FROM district_facts df
    LEFT JOIN shock_summary ss
        ON  df.state = ss.state
        AND df.district = ss.district
        AND df.commodity = ss.commodity
)
SELECT
    state,
    district,
    commodity,
    total_records,
    active_markets,
    observed_days,
    avg_modal_price,
    state_avg_modal_price,
    ROUND((avg_modal_price - state_avg_modal_price)::NUMERIC, 2) AS modal_premium_rs,
    ROUND(
        (
            (avg_modal_price - state_avg_modal_price)
            / NULLIF(state_avg_modal_price, 0)
        )::NUMERIC * 100,
        2
    ) AS modal_premium_pct,
    avg_spread_abs,
    avg_spread_pct,
    max_spread_pct,
    avg_rolling_30d_stddev,
    avg_rolling_30d_cv_pct,
    supply_shock_days,
    spike_days,
    crash_days,
    DENSE_RANK() OVER (
        PARTITION BY state, commodity
        ORDER BY avg_spread_pct DESC
    ) AS spread_bottleneck_rank,
    DENSE_RANK() OVER (
        PARTITION BY state, commodity
        ORDER BY (avg_modal_price - state_avg_modal_price) DESC
    ) AS arbitrage_premium_rank,
    DENSE_RANK() OVER (
        PARTITION BY state, commodity
        ORDER BY avg_rolling_30d_cv_pct DESC
    ) AS volatility_rank
FROM combined;
