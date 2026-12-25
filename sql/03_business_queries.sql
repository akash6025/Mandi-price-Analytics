-- =============================================================================
-- Mandi Price Analytics — Business-Question Analytical Queries
-- Dependencies: sql/01_schema.sql, sql/02_kpi_views.sql
-- =============================================================================

-- -----------------------------------------------------------------------------
-- Q1A: Best vs. Worst Selling Months per Commodity (Seasonality Index)
-- Answers: Which months consistently offer the best selling window, and how
--          strongly do prices drop during peak harvest months?
-- -----------------------------------------------------------------------------
WITH ranked_months AS (
    SELECT
        commodity,
        month_num,
        month_name,
        crop_season,
        avg_month_modal,
        overall_annual_avg_modal,
        seasonality_index,
        pct_diff_from_annual_avg,
        selling_window_signal,
        ROW_NUMBER() OVER (PARTITION BY commodity ORDER BY seasonality_index DESC) AS best_rn,
        ROW_NUMBER() OVER (PARTITION BY commodity ORDER BY seasonality_index ASC)  AS worst_rn
    FROM vw_monthly_seasonality
)
SELECT
    commodity,
    CASE WHEN best_rn = 1 THEN 'Best Selling Month' ELSE 'Lowest (Harvest Trough)' END AS window_type,
    month_name,
    crop_season,
    avg_month_modal,
    overall_annual_avg_modal,
    seasonality_index,
    pct_diff_from_annual_avg,
    selling_window_signal
FROM ranked_months
WHERE best_rn = 1 OR worst_rn = 1
ORDER BY commodity, window_type;

-- -----------------------------------------------------------------------------
-- Q1B: Full Monthly Seasonality Table (Commodity × Month)
-- -----------------------------------------------------------------------------
SELECT
    commodity,
    month_num,
    month_short,
    crop_season,
    record_count,
    avg_month_modal,
    seasonality_index,
    pct_diff_from_annual_avg,
    selling_window_rank,
    selling_window_signal
FROM vw_monthly_seasonality
ORDER BY commodity, month_num;

-- -----------------------------------------------------------------------------
-- Q1C: Indian Crop Season Performance (Kharif vs. Rabi vs. Zaid)
-- -----------------------------------------------------------------------------
SELECT
    dc.commodity,
    dd.crop_season,
    COUNT(*)                                    AS total_records,
    ROUND(AVG(f.modal_price)::NUMERIC, 2)       AS avg_modal_price,
    ROUND(MIN(f.modal_price)::NUMERIC, 2)       AS min_modal_price,
    ROUND(MAX(f.modal_price)::NUMERIC, 2)       AS max_modal_price,
    ROUND(AVG(f.price_spread_pct)::NUMERIC, 2)  AS avg_spread_pct
FROM fact_mandi_prices f
INNER JOIN dim_date dd ON f.date_key = dd.date_key
INNER JOIN dim_commodity dc ON f.commodity_id = dc.commodity_id
GROUP BY dc.commodity, dd.crop_season
ORDER BY dc.commodity, avg_modal_price DESC;

-- -----------------------------------------------------------------------------
-- Q2A: Top 5 Bottleneck Districts per Commodity by Price Spread %
-- Answers: Which districts show the widest min-to-max price spread %, signaling
--          grading inconsistency, storage stress, or transport bottlenecks?
-- (Filters to districts with >= 50 records for statistical stability.)
-- -----------------------------------------------------------------------------
SELECT
    commodity,
    spread_bottleneck_rank,
    district,
    total_records,
    active_markets,
    avg_modal_price,
    avg_spread_abs,
    avg_spread_pct,
    avg_rolling_30d_cv_pct,
    supply_shock_days
FROM vw_district_spread_arbitrage
WHERE total_records >= 50
  AND spread_bottleneck_rank <= 5
ORDER BY commodity, spread_bottleneck_rank;

-- -----------------------------------------------------------------------------
-- Q2B: Top 10 Districts by Rolling 30-Day Price Volatility (CV %)
-- Answers: Which districts experience the most unstable day-to-day wholesale prices?
-- -----------------------------------------------------------------------------
SELECT
    commodity,
    district,
    observed_days,
    avg_modal_price,
    avg_rolling_30d_stddev,
    avg_rolling_30d_cv_pct,
    supply_shock_days,
    spike_days,
    crash_days
FROM vw_district_spread_arbitrage
WHERE total_records >= 50
ORDER BY avg_rolling_30d_cv_pct DESC
LIMIT 10;

-- -----------------------------------------------------------------------------
-- Q2C: Sharpest Supply-Shock Events (Top 20 Most Extreme |Z-Score| > 2 Days)
-- Answers: On which dates and in which districts did prices swing sharpest
--          beyond 2 standard deviations of their 30-day rolling mean?
-- -----------------------------------------------------------------------------
SELECT
    price_date,
    crop_season,
    district,
    commodity,
    daily_avg_modal_price,
    rolling_30d_mean,
    rolling_30d_stddev,
    price_deviation_from_30d,
    z_score_30d,
    shock_direction
FROM vw_supply_shock_days
WHERE is_supply_shock_day = TRUE
ORDER BY ABS(z_score_30d) DESC
LIMIT 20;

-- -----------------------------------------------------------------------------
-- Q2D: Top Arbitrage Districts (Highest Modal Price Premium vs. State Avg)
-- -----------------------------------------------------------------------------
SELECT
    commodity,
    arbitrage_premium_rank,
    district,
    avg_modal_price,
    state_avg_modal_price,
    modal_premium_rs,
    modal_premium_pct,
    avg_spread_pct
FROM vw_district_spread_arbitrage
WHERE total_records >= 50
  AND arbitrage_premium_rank <= 5
ORDER BY commodity, arbitrage_premium_rank;

-- -----------------------------------------------------------------------------
-- Data Health Check: Verify Row Counts & Nullable Arrival Coverage
-- -----------------------------------------------------------------------------
SELECT
    COUNT(*)                                                                AS fact_rows,
    MIN(price_date)                                                         AS earliest_date,
    MAX(price_date)                                                         AS latest_date,
    COUNT(arrival_tonnes)                                                   AS non_null_arrivals,
    ROUND((COUNT(arrival_tonnes)::NUMERIC / NULLIF(COUNT(*), 0)) * 100, 2)  AS arrival_coverage_pct,
    SUM(CASE WHEN is_modal_out_of_range THEN 1 ELSE 0 END)                  AS flagged_out_of_range_modal
FROM fact_mandi_prices;
