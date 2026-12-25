"""Unit tests for python/02_clean_and_enrich.py using synthetic fixtures."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

MODULE_PATH = Path(__file__).resolve().parent.parent / "python" / "02_clean_and_enrich.py"
SPEC = importlib.util.spec_from_file_location("clean_and_enrich", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
clean = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(clean)


@pytest.fixture()
def raw_mapped_df() -> pd.DataFrame:
    """Synthetic canonically mapped dataset covering all cleaning & enrichment cases."""
    return pd.DataFrame(
        {
            "state": [
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Gujarat",
            ],
            "district": [
                "Nashik",
                "Nashik",
                "Amravati",
                "Amravati",
                "Pune",
                "Pune",
                "Nashik",
                "Solapur",
                "Rajkot",
            ],
            "market": [
                "Lasalgaon APMC",
                "Lasalgaon APMC",
                "Amarawati APMC",
                "APMC Amarawati",
                "Pune Market",
                "Pune Market",
                "Lasalgaon APMC",
                "Solapur APMC",
                "Rajkot APMC",
            ],
            "commodity": [
                "Onion",
                "Onion",
                "Soyabean",  # Spelling variation normalized to Soybean
                "Soybean",
                "Tomato",
                "Tomato",
                "Onion",
                "Onion",
                "Onion",
            ],
            "variety": [
                "Red",
                "Red",
                "Yellow",
                "Yellow",
                "Hybrid",
                "Hybrid",
                "Red",
                "Red",
                "Red",
            ],
            "grade": ["FAQ"] * 9,
            "price_date": [
                "15/01/2024",  # Rabi
                "15/01/2024",  # Duplicate of row 0
                "15/04/2024",  # Zaid
                "15/07/2024",  # Kharif
                "16/07/2024",  # modal out of range (kept & flagged)
                "bad-date",  # Dropped invalid date
                "17/07/2024",  # min > max (dropped)
                "18/07/2024",  # zero price (dropped)
                "19/07/2024",  # Out-of-scope state (dropped)
            ],
            "min_price": [1000, 1000, 4000, 4200, 1200, 1000, 2000, 0, 1000],
            "max_price": [1600, 1600, 4600, 4800, 1800, 1500, 1500, 1400, 1500],
            "modal_price": [1200, 1200, 4300, 4500, 2000, 1200, 1700, 1200, 1250],
            "arrival_tonnes": [np.nan] * 9,
        }
    )


def test_map_crop_season() -> None:
    assert clean.map_crop_season(1) == "Rabi"
    assert clean.map_crop_season(3) == "Rabi"
    assert clean.map_crop_season(4) == "Zaid"
    assert clean.map_crop_season(5) == "Zaid"
    assert clean.map_crop_season(6) == "Kharif"
    assert clean.map_crop_season(10) == "Kharif"
    assert clean.map_crop_season(11) == "Rabi"
    with pytest.raises(ValueError):
        clean.map_crop_season(13)


def test_standardize_market_names_merges_order_variants() -> None:
    series = pd.Series(["Amarawati APMC", "APMC Amarawati", "Lasalgaon APMC"])
    standardized, keys = clean.standardize_market_names(series)

    assert keys.iloc[0] == keys.iloc[1] == "amarawati"
    assert standardized.iloc[0] == standardized.iloc[1] == "Amarawati APMC"
    assert standardized.iloc[2] == "Lasalgaon APMC"


def test_clean_and_enrich_filters_flags_and_computes_spread(
    raw_mapped_df: pd.DataFrame,
) -> None:
    clean_df, stats = clean.clean_and_enrich(raw_mapped_df)

    assert stats["raw_rows"] == 9
    assert stats["after_state_filter"] == 8
    assert stats["dropped_invalid_dates"] == 1
    assert stats["dropped_null_or_non_positive_prices"] == 1
    assert stats["dropped_min_gt_max"] == 1
    assert stats["flagged_modal_out_of_range"] == 1
    assert stats["dropped_duplicates"] == 1
    assert stats["final_clean_rows"] == 4

    # Verify Soyabean normalized to Soybean
    assert set(clean_df["commodity"]) == {"Onion", "Soybean", "Tomato"}

    # Verify Amarawati APMC variants collapsed
    amravati_names = clean_df.loc[clean_df["district"] == "Amravati", "market_name"]
    assert amravati_names.nunique() == 1

    # Verify price_spread_pct on Onion (1600 - 1000) / 1200 * 100 = 50.0
    onion_row = clean_df[clean_df["commodity"] == "Onion"].iloc[0]
    assert onion_row["price_spread_abs"] == 600.0
    assert onion_row["price_spread_pct"] == 50.0
    assert onion_row["crop_season"] == "Rabi"

    # Verify season mapping across cleaned rows
    assert set(clean_df["crop_season"]) == {"Rabi", "Zaid", "Kharif"}

    # Verify out-of-range modal flagged on Tomato
    tomato_row = clean_df[clean_df["commodity"] == "Tomato"].iloc[0]
    assert bool(tomato_row["is_modal_out_of_range"]) is True


def test_clean_and_enrich_drop_out_of_range_option(
    raw_mapped_df: pd.DataFrame,
) -> None:
    clean_df, stats = clean.clean_and_enrich(
        raw_mapped_df, drop_out_of_range_modal=True
    )
    assert stats["dropped_modal_out_of_range"] == 1
    assert len(clean_df) == 3
    assert bool(clean_df["is_modal_out_of_range"].any()) is False


def test_build_and_export_star_schema(
    tmp_path: Path, raw_mapped_df: pd.DataFrame
) -> None:
    clean_df, _ = clean.clean_and_enrich(raw_mapped_df)
    tables = clean.build_star_schema(clean_df)

    assert set(tables.keys()) == {
        "dim_date",
        "dim_market",
        "dim_commodity",
        "fact_mandi_prices",
    }

    dim_date = tables["dim_date"]
    dim_market = tables["dim_market"]
    dim_commodity = tables["dim_commodity"]
    fact = tables["fact_mandi_prices"]

    # Primary key uniqueness & FK integrity
    assert dim_date["date_key"].is_unique
    assert dim_market["market_id"].is_unique
    assert dim_commodity["commodity_id"].is_unique
    assert fact["fact_id"].is_unique

    assert set(fact["date_key"]).issubset(set(dim_date["date_key"]))
    assert set(fact["market_id"]).issubset(set(dim_market["market_id"]))
    assert set(fact["commodity_id"]).issubset(set(dim_commodity["commodity_id"]))

    # Continuous date spine from 2024-01-15 to 2024-07-16
    assert dim_date["price_date"].min() == "2024-01-15"
    assert dim_date["price_date"].max() == "2024-07-16"

    # Export verification
    counts = clean.export_star_schema(tables, tmp_path)
    for table_name, expected_count in counts.items():
        csv_path = tmp_path / f"{table_name}.csv"
        assert csv_path.exists()
        assert len(pd.read_csv(csv_path)) == expected_count
