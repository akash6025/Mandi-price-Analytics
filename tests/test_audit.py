"""Unit tests for python/01_data_quality_audit.py using synthetic fixtures."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

MODULE_PATH = Path(__file__).resolve().parent.parent / "python" / "01_data_quality_audit.py"
SPEC = importlib.util.spec_from_file_location("data_quality_audit", MODULE_PATH)
assert SPEC is not None and SPEC.loader is not None
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


@pytest.fixture()
def sample_raw_agmarknet_df() -> pd.DataFrame:
    """Synthetic dataset covering alternate headers and every audited anomaly."""
    return pd.DataFrame(
        {
            "State": [
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Maharashtra",
                "Gujarat",
            ],
            "District Name": [
                "Nashik",
                "Nashik",
                "Amravati",
                "Amravati",
                "Pune",
                "Pune",
                "Nashik",
                "Rajkot",
            ],
            "Market Name": [
                "Lasalgaon APMC",
                "Lasalgaon APMC",
                "Amarawati APMC",
                "APMC Amarawati",
                "Pune Market",
                "Pune Market",
                "Lasalgaon APMC",
                "Rajkot APMC",
            ],
            "Commodity": [
                "Onion",
                "Onion",
                "Soybean",
                "Soybean",
                "Tomato",
                "Tomato",
                "Onion",
                "Onion",
            ],
            "Variety": [
                "Red",
                "Red",
                "Yellow",
                "Yellow",
                "Hybrid",
                "Hybrid",
                "Red",
                "Red",
            ],
            "Grade": ["FAQ", "FAQ", "FAQ", "FAQ", "FAQ", "FAQ", "FAQ", "FAQ"],
            "Price Date": [
                "15/01/2024",
                "15/01/2024",  # Exact duplicate
                "16/01/2024",
                "17/01/2024",
                "18/01/2024",
                "bad-date",  # Unparseable date
                "19/01/2024",
                "20/01/2024",
            ],
            "Min Price (Rs./Quintal)": [1000, 1000, 4500, 0, 1200, 1000, 900, 1100],
            "Max Price (Rs./Quintal)": [2000, 2000, 4000, 4800, 1800, 1500, 1900, 1600],
            "Modal Price (Rs./Quintal)": [1500, 1500, 4200, 4200, 2100, -50, 1400, 1300],
        }
    )


def test_detect_and_rename_columns_alternate_headers(
    sample_raw_agmarknet_df: pd.DataFrame,
) -> None:
    mapped_df, rename_map = audit.detect_and_rename_columns(sample_raw_agmarknet_df)

    assert "price_date" in mapped_df.columns
    assert "min_price" in mapped_df.columns
    assert "max_price" in mapped_df.columns
    assert "modal_price" in mapped_df.columns
    assert "market" in mapped_df.columns
    assert "district" in mapped_df.columns
    assert rename_map["Price Date"] == "price_date"
    assert rename_map["Min Price (Rs./Quintal)"] == "min_price"
    assert "arrival_tonnes" not in mapped_df.columns


def test_detect_and_rename_columns_missing_required_raises() -> None:
    bad_df = pd.DataFrame({"State": ["Maharashtra"], "Market": ["Pune"]})
    with pytest.raises(ValueError, match="Missing required column"):
        audit.detect_and_rename_columns(bad_df)


def test_normalize_market_key_variants() -> None:
    assert audit.normalize_market_key("Amarawati APMC") == "amarawati"
    assert audit.normalize_market_key("APMC Amarawati") == "amarawati"
    assert audit.normalize_market_key("  Lasalgaon  Market ") == "lasalgaon"


def test_audit_dataframe_detects_all_anomalies(
    sample_raw_agmarknet_df: pd.DataFrame,
) -> None:
    mapped_df, _ = audit.detect_and_rename_columns(sample_raw_agmarknet_df)
    report = audit.audit_dataframe(mapped_df)

    assert report["row_counts"]["total_rows"] == 8
    assert report["row_counts"]["in_scope_rows"] == 7
    assert report["arrival_tonnes_available"] is False

    assert report["date_range"]["min_date"] == "2024-01-15"
    assert report["date_range"]["max_date"] == "2024-01-20"
    assert report["date_range"]["unparseable_dates"] == 1

    anomalies = report["price_anomalies"]
    assert anomalies["zero_or_negative_min_price"] == 1
    assert anomalies["zero_or_negative_modal_price"] == 1
    assert anomalies["any_zero_or_negative_price"] == 2
    assert anomalies["min_greater_than_max"] == 1
    assert anomalies["modal_out_of_range"] == 2  # modal=2100 > 1800 and modal=-50 < 1000

    duplicates = report["duplicates"]
    assert duplicates["exact_duplicate_rows"] == 1
    assert duplicates["business_key_duplicate_rows"] == 1

    naming = report["inconsistent_market_naming"]
    assert naming["inconsistent_group_count"] == 1
    assert naming["inconsistent_groups"]["amarawati"] == [
        "APMC Amarawati",
        "Amarawati APMC",
    ]


def test_run_audit_writes_json_report(
    tmp_path: Path, sample_raw_agmarknet_df: pd.DataFrame
) -> None:
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    sample_raw_agmarknet_df.to_csv(raw_dir / "sample_agmarknet.csv", index=False)

    output_path = tmp_path / "processed" / "data_quality_report.json"
    report = audit.run_audit(raw_dir=raw_dir, output_path=output_path)

    assert output_path.exists()
    persisted = json.loads(output_path.read_text(encoding="utf-8"))
    assert persisted["row_counts"]["total_rows"] == 8
    assert report["source_files"][0]["file_name"] == "sample_agmarknet.csv"
    assert report["source_files"][0]["arrival_tonnes_present"] is False
