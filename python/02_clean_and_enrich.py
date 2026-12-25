"""
Data Cleaning, APMC Name Standardization, Enrichment & Star Schema Export.

Reads raw Agmarknet / Kaggle mandi price CSVs from `data/raw/`, reuses the
schema-resilient helpers from `python/01_data_quality_audit.py`, filters to the
target scope (default: Maharashtra — Onion, Tomato, Soybean), removes/flags
price anomalies, enriches with `price_spread_pct` and Indian `crop_season`, and
exports normalized Star Schema CSVs to `data/processed/`:
    - dim_date.csv
    - dim_market.csv
    - dim_commodity.csv
    - fact_mandi_prices.csv
    - cleaning_summary.json

Usage:
    python python/02_clean_and_enrich.py
    python python/02_clean_and_enrich.py --raw-dir data/raw --output-dir data/processed
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# Reuse helpers from 01_data_quality_audit.py without duplicating logic.
_AUDIT_PATH = Path(__file__).resolve().parent / "01_data_quality_audit.py"
_AUDIT_SPEC = importlib.util.spec_from_file_location("data_quality_audit", _AUDIT_PATH)
assert _AUDIT_SPEC is not None and _AUDIT_SPEC.loader is not None
_audit = importlib.util.module_from_spec(_AUDIT_SPEC)
_AUDIT_SPEC.loader.exec_module(_audit)

DEFAULT_TARGET_STATE = _audit.DEFAULT_TARGET_STATE
DEFAULT_TARGET_COMMODITIES = _audit.DEFAULT_TARGET_COMMODITIES


def map_crop_season(month: int) -> str:
    """
    Map a calendar month (1-12) to Indian agricultural crop seasons.

    - Kharif: June–October (6-10)
    - Rabi:   November–March (11, 12, 1, 2, 3)
    - Zaid:   April–May (4-5)
    """
    if month in (6, 7, 8, 9, 10):
        return "Kharif"
    if month in (11, 12, 1, 2, 3):
        return "Rabi"
    if month in (4, 5):
        return "Zaid"
    raise ValueError(f"Month must be between 1 and 12, got {month}")


def _clean_text(value: Any) -> str:
    """Normalize whitespace and casing for categorical text fields."""
    if pd.isna(value):
        return "Unknown"
    text = re.sub(r"\s+", " ", str(value).strip())
    return text if text else "Unknown"


def standardize_market_names(market_series: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    Standardize APMC market names so ordering/punctuation variants collapse to a
    single canonical display name.

    Returns `(standardized_market_name, market_key)`.
    """
    cleaned = market_series.apply(_clean_text)
    keys = cleaned.apply(_audit.normalize_market_key)

    # Choose one deterministic canonical display name per key:
    # format "<Title-Cased Core Tokens> APMC" if any variant mentions APMC/Market/Mandi,
    # otherwise "<Title-Cased Raw Most Frequent>".
    key_to_display: dict[str, str] = {}
    temp = pd.DataFrame({"raw": cleaned, "key": keys})

    for key, group in temp.groupby("key", sort=True):
        variants = group["raw"].tolist()
        has_apmc_tag = any(
            re.search(r"\b(apmc|market|mandi)\b", v, flags=re.IGNORECASE)
            for v in variants
        )
        # Prefer the most frequent raw variant as base to preserve original spelling
        counts = pd.Series(variants).value_counts()
        best_raw = str(counts.index[0])
        if has_apmc_tag and key:
            core_words = [w for w in key.split() if w]
            display = f"{' '.join(core_words).title()} APMC"
        else:
            display = best_raw.title()
        key_to_display[key] = display

    standardized = keys.map(key_to_display)
    return standardized, keys


def canonicalize_commodity(raw_name: str, target_commodities: tuple[str, ...] | list[str] | None) -> str:
    """Normalize commodity naming (e.g., 'Soyabean' -> 'Soybean')."""
    text = _clean_text(raw_name)
    lower = text.lower()
    if "soyabean" in lower or "soybean" in lower:
        return "Soybean"
    if target_commodities:
        for target in target_commodities:
            if target.lower() in lower:
                return target.title()
    return text.title()


def clean_and_enrich(
    df: pd.DataFrame,
    target_state: str | None = DEFAULT_TARGET_STATE,
    target_commodities: tuple[str, ...] | list[str] | None = DEFAULT_TARGET_COMMODITIES,
    drop_out_of_range_modal: bool = False,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """
    Clean, filter, standardize, deduplicate, and enrich a raw mandi DataFrame.

    Returns `(clean_df, stats_dict)`.
    """
    work = df.copy()
    for col in _audit.CANONICAL_COLUMNS:
        if col not in work.columns:
            work[col] = np.nan

    stats: dict[str, Any] = {
        "raw_rows": int(len(work)),
        "target_state": target_state,
        "target_commodities": list(target_commodities) if target_commodities else None,
        "drop_out_of_range_modal": drop_out_of_range_modal,
    }

    # Normalize text columns before filtering
    work["state"] = work["state"].apply(_clean_text).str.title()
    work["district"] = work["district"].apply(_clean_text).str.title()
    work["variety"] = work["variety"].apply(_clean_text)
    work["grade"] = work["grade"].apply(_clean_text)

    # Filter to target state & commodities
    if target_state:
        work = work[work["state"].str.lower() == target_state.strip().lower()].copy()
    stats["after_state_filter"] = int(len(work))

    if target_commodities:
        lower_targets = [c.strip().lower() for c in target_commodities]
        # Handle "soyabean" spelling variation transparently
        if "soybean" in lower_targets and "soyabean" not in lower_targets:
            lower_targets.append("soyabean")
        comm_lower = work["commodity"].astype("string").str.strip().str.lower()
        comm_mask = comm_lower.apply(
            lambda val: any(t in val for t in lower_targets) if pd.notna(val) else False
        )
        work = work[comm_mask].copy()
    stats["after_commodity_filter"] = int(len(work))

    work["commodity"] = work["commodity"].apply(
        lambda val: canonicalize_commodity(val, target_commodities)
    )

    # Standardize APMC market names
    work["market_name"], work["market_key"] = standardize_market_names(work["market"])

    # Parse dates & drop unparseable
    work["price_date"] = _audit.parse_date_series(work["price_date"])
    before_dates = len(work)
    work = work[work["price_date"].notna()].copy()
    stats["dropped_invalid_dates"] = int(before_dates - len(work))

    # Parse numeric prices & optional arrival_tonnes
    work["min_price"] = _audit.parse_price_series(work["min_price"]).astype(float)
    work["max_price"] = _audit.parse_price_series(work["max_price"]).astype(float)
    work["modal_price"] = _audit.parse_price_series(work["modal_price"]).astype(float)
    work["arrival_tonnes"] = pd.to_numeric(work["arrival_tonnes"], errors="coerce")

    # Drop null or zero/negative prices
    before_pos = len(work)
    valid_price_mask = (
        work["min_price"].notna()
        & work["max_price"].notna()
        & work["modal_price"].notna()
        & (work["min_price"] > 0)
        & (work["max_price"] > 0)
        & (work["modal_price"] > 0)
    )
    work = work[valid_price_mask].copy()
    stats["dropped_null_or_non_positive_prices"] = int(before_pos - len(work))

    # Drop inverted prices (min_price > max_price)
    before_inv = len(work)
    work = work[work["min_price"] <= work["max_price"]].copy()
    stats["dropped_min_gt_max"] = int(before_inv - len(work))

    # Flag (and optionally drop) modal_price outside [min_price, max_price]
    work["is_modal_out_of_range"] = (
        (work["modal_price"] < work["min_price"])
        | (work["modal_price"] > work["max_price"])
    )
    stats["flagged_modal_out_of_range"] = int(work["is_modal_out_of_range"].sum())
    if drop_out_of_range_modal:
        before_oor = len(work)
        work = work[~work["is_modal_out_of_range"]].copy()
        stats["dropped_modal_out_of_range"] = int(before_oor - len(work))
    else:
        stats["dropped_modal_out_of_range"] = 0

    # Deduplicate on standardized business key
    before_dedup = len(work)
    dedup_keys = [
        "state",
        "district",
        "market_name",
        "commodity",
        "variety",
        "grade",
        "price_date",
    ]
    work = work.sort_values(dedup_keys).drop_duplicates(subset=dedup_keys, keep="last")
    stats["dropped_duplicates"] = int(before_dedup - len(work))

    # Enrich with spread metrics and Indian crop season
    work["price_spread_abs"] = (work["max_price"] - work["min_price"]).round(2)
    work["price_spread_pct"] = (
        ((work["max_price"] - work["min_price"]) / work["modal_price"]) * 100.0
    ).round(2)
    work["crop_season"] = work["price_date"].dt.month.apply(map_crop_season)
    work["date_key"] = work["price_date"].dt.strftime("%Y%m%d").astype(int)

    work = work.reset_index(drop=True)
    stats["final_clean_rows"] = int(len(work))
    stats["arrival_tonnes_non_null_rows"] = int(work["arrival_tonnes"].notna().sum())
    return work, stats


def build_star_schema(
    clean_df: pd.DataFrame,
) -> dict[str, pd.DataFrame]:
    """
    Build normalized Star Schema DataFrames from cleaned mandi records.

    Returns dict with keys: `dim_date`, `dim_market`, `dim_commodity`, `fact_mandi_prices`.
    """
    if clean_df.empty:
        raise ValueError("Cannot build Star Schema from an empty cleaned DataFrame.")

    # dim_date: continuous daily calendar spanning min to max observed date
    min_dt = clean_df["price_date"].min()
    max_dt = clean_df["price_date"].max()
    date_spine = pd.date_range(start=min_dt, end=max_dt, freq="D")

    dim_date = pd.DataFrame({"price_date": date_spine})
    dim_date["date_key"] = dim_date["price_date"].dt.strftime("%Y%m%d").astype(int)
    dim_date["year"] = dim_date["price_date"].dt.year.astype(int)
    dim_date["quarter"] = dim_date["price_date"].dt.quarter.astype(int)
    dim_date["month_num"] = dim_date["price_date"].dt.month.astype(int)
    dim_date["month_name"] = dim_date["price_date"].dt.strftime("%B")
    dim_date["month_short"] = dim_date["price_date"].dt.strftime("%b")
    dim_date["year_month"] = dim_date["price_date"].dt.strftime("%Y-%m")
    dim_date["week_of_year"] = dim_date["price_date"].dt.isocalendar().week.astype(int)
    dim_date["day_of_month"] = dim_date["price_date"].dt.day.astype(int)
    dim_date["day_of_week"] = (dim_date["price_date"].dt.day_of_week + 1).astype(int)
    dim_date["day_name"] = dim_date["price_date"].dt.strftime("%A")
    dim_date["is_weekend"] = dim_date["day_of_week"].isin([6, 7])
    dim_date["crop_season"] = dim_date["month_num"].apply(map_crop_season)
    dim_date["price_date"] = dim_date["price_date"].dt.strftime("%Y-%m-%d")

    dim_date = dim_date[
        [
            "date_key",
            "price_date",
            "year",
            "quarter",
            "month_num",
            "month_name",
            "month_short",
            "year_month",
            "week_of_year",
            "day_of_month",
            "day_of_week",
            "day_name",
            "is_weekend",
            "crop_season",
        ]
    ]

    # dim_market
    dim_market = (
        clean_df[["market_name", "district", "state", "market_key"]]
        .drop_duplicates()
        .sort_values(["state", "district", "market_name"])
        .reset_index(drop=True)
    )
    dim_market.insert(0, "market_id", np.arange(1, len(dim_market) + 1, dtype=int))

    # dim_commodity
    dim_commodity = (
        clean_df[["commodity", "variety", "grade"]]
        .drop_duplicates()
        .sort_values(["commodity", "variety", "grade"])
        .reset_index(drop=True)
    )
    dim_commodity.insert(
        0, "commodity_id", np.arange(1, len(dim_commodity) + 1, dtype=int)
    )

    # fact_mandi_prices
    fact = clean_df.merge(
        dim_market[["market_id", "market_name", "district", "state"]],
        on=["market_name", "district", "state"],
        how="left",
    ).merge(
        dim_commodity[["commodity_id", "commodity", "variety", "grade"]],
        on=["commodity", "variety", "grade"],
        how="left",
    )

    fact = fact.sort_values(["price_date", "market_id", "commodity_id"]).reset_index(
        drop=True
    )
    fact["price_date"] = fact["price_date"].dt.strftime("%Y-%m-%d")
    fact["min_price"] = fact["min_price"].round(2)
    fact["max_price"] = fact["max_price"].round(2)
    fact["modal_price"] = fact["modal_price"].round(2)

    fact_mandi_prices = fact[
        [
            "date_key",
            "price_date",
            "market_id",
            "commodity_id",
            "min_price",
            "max_price",
            "modal_price",
            "price_spread_abs",
            "price_spread_pct",
            "arrival_tonnes",
            "is_modal_out_of_range",
            "crop_season",
        ]
    ].copy()
    fact_mandi_prices.insert(
        0, "fact_id", np.arange(1, len(fact_mandi_prices) + 1, dtype=int)
    )

    return {
        "dim_date": dim_date,
        "dim_market": dim_market,
        "dim_commodity": dim_commodity,
        "fact_mandi_prices": fact_mandi_prices,
    }


def export_star_schema(
    tables: dict[str, pd.DataFrame], output_dir: Path
) -> dict[str, int]:
    """Write Star Schema CSV files to `output_dir` and return row counts."""
    output_dir.mkdir(parents=True, exist_ok=True)
    row_counts: dict[str, int] = {}
    for name, frame in tables.items():
        out_path = output_dir / f"{name}.csv"
        frame.to_csv(out_path, index=False, encoding="utf-8")
        row_counts[name] = int(len(frame))
    return row_counts


def run_pipeline(
    raw_dir: Path,
    output_dir: Path,
    target_state: str | None = DEFAULT_TARGET_STATE,
    target_commodities: tuple[str, ...] | list[str] | None = DEFAULT_TARGET_COMMODITIES,
    drop_out_of_range_modal: bool = False,
) -> dict[str, Any]:
    """Execute full cleaning, enrichment, and Star Schema CSV export pipeline."""
    raw_df, file_summaries = _audit.load_raw_csvs(raw_dir)
    clean_df, stats = clean_and_enrich(
        raw_df,
        target_state=target_state,
        target_commodities=target_commodities,
        drop_out_of_range_modal=drop_out_of_range_modal,
    )
    tables = build_star_schema(clean_df)
    table_counts = export_star_schema(tables, output_dir)

    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_files": [f["file_name"] for f in file_summaries],
        "cleaning_stats": stats,
        "exported_tables": table_counts,
    }
    summary_path = output_dir / "cleaning_summary.json"
    with summary_path.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)

    print("=" * 68)
    print("MANDI PRICE CLEANING & STAR SCHEMA EXPORT SUMMARY")
    print("=" * 68)
    print(f"Raw rows loaded                 : {stats['raw_rows']:,}")
    print(f"After state filter              : {stats['after_state_filter']:,}")
    print(f"After commodity filter          : {stats['after_commodity_filter']:,}")
    print(f"Dropped invalid dates           : {stats['dropped_invalid_dates']:,}")
    print(
        f"Dropped null/zero/neg prices    : {stats['dropped_null_or_non_positive_prices']:,}"
    )
    print(f"Dropped min_price > max_price   : {stats['dropped_min_gt_max']:,}")
    print(f"Flagged modal outside [min,max] : {stats['flagged_modal_out_of_range']:,}")
    print(f"Dropped modal out-of-range      : {stats['dropped_modal_out_of_range']:,}")
    print(f"Dropped duplicates              : {stats['dropped_duplicates']:,}")
    print(f"Final clean fact rows           : {stats['final_clean_rows']:,}")
    print("-" * 68)
    print("Exported Star Schema CSVs:")
    for name, count in table_counts.items():
        print(f"  {output_dir / f'{name}.csv'} -> {count:,} rows")
    print(f"Summary saved to: {summary_path}")
    print("=" * 68)

    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Clean, standardize, enrich, and export Star Schema CSVs."
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory containing raw CSV files (default: data/raw).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed"),
        help="Directory for processed Star Schema CSVs (default: data/processed).",
    )
    parser.add_argument(
        "--state",
        type=str,
        default=DEFAULT_TARGET_STATE,
        help="Target state to filter (default: Maharashtra).",
    )
    parser.add_argument(
        "--commodities",
        nargs="+",
        default=list(DEFAULT_TARGET_COMMODITIES),
        help="Target commodities to filter (default: Onion Tomato Soybean).",
    )
    parser.add_argument(
        "--drop-out-of-range-modal",
        action="store_true",
        help="Drop rows where modal_price is outside [min_price, max_price] instead of only flagging.",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run_pipeline(
        raw_dir=args.raw_dir,
        output_dir=args.output_dir,
        target_state=args.state,
        target_commodities=args.commodities,
        drop_out_of_range_modal=args.drop_out_of_range_modal,
    )
