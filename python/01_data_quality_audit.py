"""
Data Quality Audit for raw Agmarknet / data.gov.in mandi price CSV files.

Scans `data/raw/` for CSV files, auto-detects column name variations across
Agmarknet / Kaggle schemas, and writes a structured JSON audit report to
`data/processed/data_quality_report.json` alongside a console summary.

Usage:
    python python/01_data_quality_audit.py
    python python/01_data_quality_audit.py --raw-dir data/raw --output data/processed/data_quality_report.json
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Schema-resilient column alias mapping
# ---------------------------------------------------------------------------
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "state": ("state", "state_name", "statename"),
    "district": ("district", "district_name", "districtname"),
    "market": (
        "market",
        "market_name",
        "marketname",
        "apmc",
        "apmc_name",
        "mandi",
        "mandi_name",
    ),
    "commodity": ("commodity", "commodity_name", "commodityname", "crop"),
    "variety": ("variety", "variety_name", "crop_variety"),
    "grade": ("grade", "quality_grade", "faq_grade"),
    "price_date": (
        "arrival_date",
        "price_date",
        "date",
        "reported_date",
        "trade_date",
        "recorded_date",
    ),
    "min_price": (
        "min_price",
        "min_price_rs_quintal",
        "min_x0020_price",
        "minimum_price",
        "min_rate",
    ),
    "max_price": (
        "max_price",
        "max_price_rs_quintal",
        "max_x0020_price",
        "maximum_price",
        "max_rate",
    ),
    "modal_price": (
        "modal_price",
        "modal_price_rs_quintal",
        "modal_x0020_price",
        "modal_rate",
    ),
    "arrival_tonnes": (
        "arrival_tonnes",
        "arrivals_tonnes",
        "arrivals",
        "arrival",
        "arrival_qty",
        "arrival_quantity",
        "arrivals_in_tonnes",
        "quantity",
        "tonnage",
    ),
}

REQUIRED_COLUMNS: tuple[str, ...] = (
    "price_date",
    "market",
    "commodity",
    "min_price",
    "max_price",
    "modal_price",
)

CANONICAL_COLUMNS: tuple[str, ...] = tuple(COLUMN_ALIASES.keys())

DEFAULT_TARGET_STATE = "Maharashtra"
DEFAULT_TARGET_COMMODITIES = ("Onion", "Tomato", "Soybean")

MARKET_STOP_WORDS: frozenset[str] = frozenset(
    {"apmc", "mandi", "market", "committee", "yard", "produce", "agricultural", "agri"}
)


def _normalize_header(name: str) -> str:
    """Normalize a raw CSV column header for alias matching."""
    cleaned = name.strip().lower()
    cleaned = cleaned.replace("rs./quintal", "rs_quintal")
    cleaned = cleaned.replace("rs/quintal", "rs_quintal")
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned)
    return cleaned.strip("_")


def detect_and_rename_columns(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, str]]:
    """
    Map raw CSV column names to the canonical schema.

    Returns the renamed DataFrame (keeping only canonical columns plus any
    unmapped originals untouched) and a dict mapping `{raw_col: canonical_col}`.
    Raises `ValueError` if any required canonical column is missing.
    """
    alias_lookup: dict[str, str] = {}
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            alias_lookup[_normalize_header(alias)] = canonical

    rename_map: dict[str, str] = {}
    used_canonicals: set[str] = set()

    for raw_col in df.columns:
        normalized = _normalize_header(str(raw_col))
        canonical = alias_lookup.get(normalized)
        if canonical and canonical not in used_canonicals:
            rename_map[raw_col] = canonical
            used_canonicals.add(canonical)

    missing_required = [col for col in REQUIRED_COLUMNS if col not in used_canonicals]
    if missing_required:
        raise ValueError(
            f"Missing required column(s) {missing_required}. "
            f"Detected columns: {list(df.columns)}. "
            f"Matched mapping: {rename_map}."
        )

    renamed_df = df.rename(columns=rename_map).copy()
    return renamed_df, rename_map


def read_csv_resilient(csv_path: Path) -> pd.DataFrame:
    """Read a CSV file trying UTF-8-SIG, UTF-8, and Latin-1 encodings."""
    last_error: Exception | None = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return pd.read_csv(csv_path, encoding=encoding, low_memory=False)
        except UnicodeDecodeError as exc:
            last_error = exc
    raise UnicodeDecodeError(
        "utf-8", b"", 0, 1, f"Unable to decode {csv_path}: {last_error}"
    )


def load_raw_csvs(raw_dir: Path) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Load, schema-map, and concatenate all CSV files in `raw_dir`."""
    if not raw_dir.exists():
        raise FileNotFoundError(f"Raw data directory not found: {raw_dir}")

    csv_files = sorted(raw_dir.glob("*.csv"))
    if not csv_files:
        raise FileNotFoundError(
            f"No CSV files found in '{raw_dir}'. "
            "Place your Agmarknet / Kaggle mandi price CSV file(s) there and rerun."
        )

    frames: list[pd.DataFrame] = []
    file_summaries: list[dict[str, Any]] = []

    for csv_path in csv_files:
        raw_df = read_csv_resilient(csv_path)
        mapped_df, rename_map = detect_and_rename_columns(raw_df)

        keep_cols = [col for col in CANONICAL_COLUMNS if col in mapped_df.columns]
        standardized = mapped_df[keep_cols].copy()

        # Ensure optional columns exist so multi-file concatenation aligns cleanly.
        for col in CANONICAL_COLUMNS:
            if col not in standardized.columns:
                standardized[col] = np.nan

        standardized = standardized[list(CANONICAL_COLUMNS)]
        standardized["_source_file"] = csv_path.name
        frames.append(standardized)

        file_summaries.append(
            {
                "file_name": csv_path.name,
                "row_count": int(len(raw_df)),
                "raw_columns": [str(c) for c in raw_df.columns],
                "mapped_columns": {str(k): v for k, v in rename_map.items()},
                "arrival_tonnes_present": "arrival_tonnes" in mapped_df.columns,
            }
        )

    combined = pd.concat(frames, ignore_index=True)
    return combined, file_summaries


def parse_price_series(series: pd.Series) -> pd.Series:
    """Coerce price strings (handling commas/currency symbols) to numeric floats."""
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")
    cleaned = (
        series.astype("string")
        .str.replace(",", "", regex=False)
        .str.replace("Rs.", "", regex=False)
        .str.replace("₹", "", regex=False)
        .str.strip()
    )
    return pd.to_numeric(cleaned, errors="coerce")


def parse_date_series(series: pd.Series) -> pd.Series:
    """
    Parse Agmarknet dates robustly (supports DD/MM/YYYY, DD-MM-YYYY, YYYY-MM-DD,
    and Excel-style formats).
    """
    if pd.api.types.is_datetime64_any_dtype(series):
        return series

    raw_str = series.astype("string").str.strip()
    # Try ISO format first where applicable, then day-first fallback.
    iso_mask = raw_str.str.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}", na=False)
    parsed = pd.Series(pd.NaT, index=series.index, dtype="datetime64[ns]")

    if iso_mask.any():
        parsed.loc[iso_mask] = pd.to_datetime(
            raw_str.loc[iso_mask], errors="coerce", format="mixed", dayfirst=False
        )
    if (~iso_mask).any():
        parsed.loc[~iso_mask] = pd.to_datetime(
            raw_str.loc[~iso_mask], errors="coerce", format="mixed", dayfirst=True
        )
    return parsed


def normalize_market_key(name: str) -> str:
    """
    Build an order-independent canonical key for APMC market names.

    Example:
        "Amarawati APMC" -> "amarawati"
        "APMC Amarawati" -> "amarawati"
        "Lasalgaon (Onion) Market" -> "lasalgaon onion"
    """
    lowered = name.strip().lower()
    alnum = re.sub(r"[^a-z0-9\s]", " ", lowered)
    tokens = [tok for tok in alnum.split() if tok and tok not in MARKET_STOP_WORDS]
    if not tokens:
        tokens = alnum.split()
    return " ".join(sorted(tokens))


def find_inconsistent_market_names(market_series: pd.Series) -> dict[str, Any]:
    """Identify distinct raw APMC market strings that map to the same canonical key."""
    non_null = market_series.dropna().astype(str)
    distinct_raw = sorted(set(non_null))

    groups: dict[str, list[str]] = {}
    for raw_name in distinct_raw:
        if not raw_name.strip():
            continue
        key = normalize_market_key(raw_name)
        groups.setdefault(key, []).append(raw_name)

    inconsistent = {
        key: sorted(variants)
        for key, variants in sorted(groups.items())
        if len(variants) > 1
    }

    return {
        "distinct_raw_market_names": len(distinct_raw),
        "distinct_canonical_keys": len(groups),
        "inconsistent_group_count": len(inconsistent),
        "inconsistent_groups": inconsistent,
    }


def _pct(count: int, total: int) -> float:
    return round((count / total) * 100.0, 2) if total > 0 else 0.0


def audit_dataframe(
    df: pd.DataFrame,
    source_files: list[dict[str, Any]] | None = None,
    target_state: str | None = DEFAULT_TARGET_STATE,
    target_commodities: tuple[str, ...] | list[str] | None = DEFAULT_TARGET_COMMODITIES,
) -> dict[str, Any]:
    """Run all data quality checks against a canonically mapped DataFrame."""
    work = df.copy()
    for col in CANONICAL_COLUMNS:
        if col not in work.columns:
            work[col] = np.nan

    total_rows = int(len(work))

    # Null rates per canonical column
    null_rates: dict[str, dict[str, Any]] = {}
    for col in CANONICAL_COLUMNS:
        null_count = int(work[col].isna().sum())
        if pd.api.types.is_string_dtype(work[col]) or work[col].dtype == object:
            blank_mask = work[col].notna() & (work[col].astype(str).str.strip() == "")
            null_count += int(blank_mask.sum())
        null_rates[col] = {
            "null_count": null_count,
            "null_pct": _pct(null_count, total_rows),
        }

    # Date parsing check
    parsed_dates = parse_date_series(work["price_date"])
    unparseable_dates = int((work["price_date"].notna() & parsed_dates.isna()).sum())
    valid_dates = parsed_dates.dropna()
    date_range = {
        "min_date": valid_dates.min().strftime("%Y-%m-%d") if not valid_dates.empty else None,
        "max_date": valid_dates.max().strftime("%Y-%m-%d") if not valid_dates.empty else None,
        "unparseable_dates": unparseable_dates,
        "unparseable_pct": _pct(unparseable_dates, total_rows),
    }

    # Price coercion & anomaly checks
    min_p = parse_price_series(work["min_price"])
    max_p = parse_price_series(work["max_price"])
    modal_p = parse_price_series(work["modal_price"])

    non_numeric_prices = {
        "min_price": int((work["min_price"].notna() & min_p.isna()).sum()),
        "max_price": int((work["max_price"].notna() & max_p.isna()).sum()),
        "modal_price": int((work["modal_price"].notna() & modal_p.isna()).sum()),
    }

    zero_neg_min = int((min_p.notna() & (min_p <= 0)).sum())
    zero_neg_max = int((max_p.notna() & (max_p <= 0)).sum())
    zero_neg_modal = int((modal_p.notna() & (modal_p <= 0)).sum())
    any_zero_neg = int(
        (
            (min_p.notna() & (min_p <= 0))
            | (max_p.notna() & (max_p <= 0))
            | (modal_p.notna() & (modal_p <= 0))
        ).sum()
    )

    both_minmax = min_p.notna() & max_p.notna()
    min_gt_max = int((both_minmax & (min_p > max_p)).sum())

    all_three_valid = (
        min_p.notna() & max_p.notna() & modal_p.notna() & (min_p <= max_p)
    )
    modal_out_of_range = int(
        (all_three_valid & ((modal_p < min_p) | (modal_p > max_p))).sum()
    )

    # Duplicate checks
    canonical_only = work[list(CANONICAL_COLUMNS)]
    exact_dups = int(canonical_only.duplicated(keep="first").sum())

    key_cols = [
        col
        for col in ("state", "district", "market", "commodity", "variety", "grade", "price_date")
        if col in work.columns and work[col].notna().any()
    ]
    key_frame = work[key_cols].copy()
    if "price_date" in key_frame.columns:
        key_frame["price_date"] = parsed_dates.dt.strftime("%Y-%m-%d")
    for col in key_cols:
        if col != "price_date":
            key_frame[col] = key_frame[col].astype("string").str.strip().str.lower()
    business_key_dups = int(key_frame.duplicated(keep="first").sum()) if key_cols else 0

    # Market naming consistency
    market_naming = find_inconsistent_market_names(work["market"])

    # In-scope preview (Maharashtra + target commodities)
    in_scope_mask = pd.Series(True, index=work.index)
    if target_state and work["state"].notna().any():
        in_scope_mask &= (
            work["state"].astype("string").str.strip().str.lower()
            == target_state.strip().lower()
        )
    if target_commodities and work["commodity"].notna().any():
        lower_targets = {c.strip().lower() for c in target_commodities}
        comm_norm = work["commodity"].astype("string").str.strip().str.lower()
        in_scope_mask &= comm_norm.apply(
            lambda val: any(t in val for t in lower_targets) if pd.notna(val) else False
        )
    in_scope_rows = int(in_scope_mask.sum())

    arrival_present = bool(work["arrival_tonnes"].notna().any())

    report: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_files": source_files or [],
        "row_counts": {
            "total_rows": total_rows,
            "in_scope_rows": in_scope_rows,
            "in_scope_filter": {
                "state": target_state,
                "commodities": list(target_commodities) if target_commodities else None,
            },
        },
        "column_presence": {
            col: bool(work[col].notna().any()) for col in CANONICAL_COLUMNS
        },
        "arrival_tonnes_available": arrival_present,
        "date_range": date_range,
        "null_rates": null_rates,
        "price_anomalies": {
            "non_numeric_prices": non_numeric_prices,
            "zero_or_negative_min_price": zero_neg_min,
            "zero_or_negative_max_price": zero_neg_max,
            "zero_or_negative_modal_price": zero_neg_modal,
            "any_zero_or_negative_price": any_zero_neg,
            "any_zero_or_negative_pct": _pct(any_zero_neg, total_rows),
            "min_greater_than_max": min_gt_max,
            "min_greater_than_max_pct": _pct(min_gt_max, total_rows),
            "modal_out_of_range": modal_out_of_range,
            "modal_out_of_range_pct": _pct(modal_out_of_range, total_rows),
        },
        "duplicates": {
            "exact_duplicate_rows": exact_dups,
            "exact_duplicate_pct": _pct(exact_dups, total_rows),
            "business_key_columns": key_cols,
            "business_key_duplicate_rows": business_key_dups,
            "business_key_duplicate_pct": _pct(business_key_dups, total_rows),
        },
        "inconsistent_market_naming": market_naming,
    }
    return report


def print_audit_summary(report: dict[str, Any]) -> None:
    """Print a concise human-readable audit summary to stdout."""
    rows = report["row_counts"]
    dr = report["date_range"]
    pa = report["price_anomalies"]
    dups = report["duplicates"]
    mkt = report["inconsistent_market_naming"]

    print("=" * 68)
    print("MANDI PRICE DATA QUALITY AUDIT SUMMARY")
    print("=" * 68)
    print(f"Total raw rows       : {rows['total_rows']:,}")
    print(
        f"In-scope rows        : {rows['in_scope_rows']:,} "
        f"(state={rows['in_scope_filter']['state']}, "
        f"commodities={rows['in_scope_filter']['commodities']})"
    )
    print(f"Date range           : {dr['min_date']} to {dr['max_date']}")
    print(f"Unparseable dates    : {dr['unparseable_dates']:,} ({dr['unparseable_pct']}%)")
    print(
        f"arrival_tonnes data  : "
        f"{'Available' if report['arrival_tonnes_available'] else 'Not present (nullable)'}"
    )
    print("-" * 68)
    print("Price Anomalies:")
    print(
        f"  Zero/negative prices (any) : {pa['any_zero_or_negative_price']:,} "
        f"({pa['any_zero_or_negative_pct']}%)"
    )
    print(
        f"  min_price > max_price      : {pa['min_greater_than_max']:,} "
        f"({pa['min_greater_than_max_pct']}%)"
    )
    print(
        f"  modal outside [min, max]   : {pa['modal_out_of_range']:,} "
        f"({pa['modal_out_of_range_pct']}%)"
    )
    print("-" * 68)
    print("Duplicates:")
    print(
        f"  Exact duplicate rows       : {dups['exact_duplicate_rows']:,} "
        f"({dups['exact_duplicate_pct']}%)"
    )
    print(
        f"  Business-key duplicates    : {dups['business_key_duplicate_rows']:,} "
        f"({dups['business_key_duplicate_pct']}%)"
    )
    print("-" * 68)
    print("APMC Market Naming Consistency:")
    print(f"  Distinct raw names         : {mkt['distinct_raw_market_names']:,}")
    print(f"  Distinct canonical keys    : {mkt['distinct_canonical_keys']:,}")
    print(f"  Inconsistent name groups   : {mkt['inconsistent_group_count']:,}")
    for key, variants in list(mkt["inconsistent_groups"].items())[:10]:
        print(f"    - {key}: {variants}")
    print("=" * 68)


def run_audit(
    raw_dir: Path,
    output_path: Path,
    target_state: str | None = DEFAULT_TARGET_STATE,
    target_commodities: tuple[str, ...] | list[str] | None = DEFAULT_TARGET_COMMODITIES,
) -> dict[str, Any]:
    """Load raw CSVs, audit them, write JSON report, and print summary."""
    combined_df, file_summaries = load_raw_csvs(raw_dir)
    report = audit_dataframe(
        combined_df,
        source_files=file_summaries,
        target_state=target_state,
        target_commodities=target_commodities,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print_audit_summary(report)
    print(f"Audit report saved to: {output_path}")
    return report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit raw Agmarknet / data.gov.in mandi price CSV files."
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=Path("data/raw"),
        help="Directory containing raw CSV files (default: data/raw).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/processed/data_quality_report.json"),
        help="Output JSON report path (default: data/processed/data_quality_report.json).",
    )
    parser.add_argument(
        "--state",
        type=str,
        default=DEFAULT_TARGET_STATE,
        help="Target state for in-scope preview count (default: Maharashtra).",
    )
    parser.add_argument(
        "--commodities",
        nargs="+",
        default=list(DEFAULT_TARGET_COMMODITIES),
        help="Target commodities for in-scope preview count (default: Onion Tomato Soybean).",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run_audit(
        raw_dir=args.raw_dir,
        output_path=args.output,
        target_state=args.state,
        target_commodities=args.commodities,
    )
