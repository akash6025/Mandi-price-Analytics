"""
Idempotent Bulk Loader for PostgreSQL Star Schema (`mandi_analytics`).

1. Loads PostgreSQL credentials from `.env` via `python-dotenv`.
2. Ensures Star Schema tables & indexes exist by executing `sql/01_schema.sql`.
3. Atomically truncates and bulk-loads all 4 CSVs from `data/processed/` using
   PostgreSQL `COPY FROM STDIN` (handles nullable `arrival_tonnes` cleanly).
4. Verifies exact row counts between each CSV file and its PostgreSQL table.

Usage:
    python python/03_load_to_postgres.py
    python python/03_load_to_postgres.py --data-dir data/processed --schema-sql sql/01_schema.sql
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, Engine

# Load order respects foreign-key dependencies (dimensions first, fact last).
TABLE_LOAD_ORDER: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "dim_date",
        (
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
        ),
    ),
    (
        "dim_market",
        ("market_id", "market_name", "district", "state", "market_key"),
    ),
    (
        "dim_commodity",
        ("commodity_id", "commodity", "variety", "grade"),
    ),
    (
        "fact_mandi_prices",
        (
            "fact_id",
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
        ),
    ),
)


def build_engine_from_env(env_path: Path | None = None) -> Engine:
    """Create a SQLAlchemy Engine from `.env` PostgreSQL variables."""
    if env_path is not None:
        load_dotenv(dotenv_path=env_path)
    else:
        load_dotenv()

    required_vars = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
    missing = [var for var in required_vars if not os.getenv(var)]
    if missing:
        raise EnvironmentError(
            f"Missing required environment variable(s) in .env: {missing}. "
            "Copy .env.example to .env and fill in your PostgreSQL credentials."
        )

    url = URL.create(
        drivername="postgresql+psycopg2",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.environ["DB_HOST"],
        port=int(os.environ["DB_PORT"]),
        database=os.environ["DB_NAME"],
    )
    return create_engine(url, pool_pre_ping=True, future=True)


def count_csv_rows(csv_path: Path) -> int:
    """Count data rows in a CSV file (excluding header line)."""
    with csv_path.open("r", encoding="utf-8") as fh:
        # Subtract 1 for the header row
        return max(sum(1 for _ in fh) - 1, 0)


def apply_schema(engine: Engine, schema_sql_path: Path) -> None:
    """Execute the Star Schema DDL script idempotently."""
    if not schema_sql_path.exists():
        raise FileNotFoundError(f"Schema SQL file not found: {schema_sql_path}")
    ddl = schema_sql_path.read_text(encoding="utf-8")
    raw_conn = engine.raw_connection()
    try:
        with raw_conn.cursor() as cursor:
            cursor.execute(ddl)
        raw_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()


def load_star_schema(engine: Engine, data_dir: Path) -> dict[str, dict[str, int | bool]]:
    """
    Truncate and bulk-load all Star Schema CSVs inside a single atomic transaction.

    Returns a verification dict:
        `{table_name: {"csv_rows": int, "db_rows": int, "matched": bool}}`
    """
    csv_paths: dict[str, Path] = {}
    csv_counts: dict[str, int] = {}

    for table_name, _ in TABLE_LOAD_ORDER:
        path = data_dir / f"{table_name}.csv"
        if not path.exists():
            raise FileNotFoundError(
                f"Expected processed CSV not found: {path}. "
                "Run 'python python/02_clean_and_enrich.py' first."
            )
        csv_paths[table_name] = path
        csv_counts[table_name] = count_csv_rows(path)

    raw_conn = engine.raw_connection()
    try:
        with raw_conn.cursor() as cursor:
            # Idempotent reload: clear fact first via CASCADE
            cursor.execute(
                "TRUNCATE TABLE fact_mandi_prices, dim_date, dim_market, dim_commodity "
                "RESTART IDENTITY CASCADE;"
            )
            for table_name, columns in TABLE_LOAD_ORDER:
                col_list = ", ".join(columns)
                copy_sql = (
                    f"COPY {table_name} ({col_list}) "
                    "FROM STDIN WITH (FORMAT CSV, HEADER TRUE, NULL '');"
                )
                with csv_paths[table_name].open("r", encoding="utf-8") as fh:
                    cursor.copy_expert(copy_sql, fh)
        raw_conn.commit()
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()

    verification: dict[str, dict[str, int | bool]] = {}
    with engine.connect() as conn:
        for table_name, _ in TABLE_LOAD_ORDER:
            db_count = int(
                conn.execute(text(f"SELECT COUNT(*) FROM {table_name};")).scalar_one()
            )
            csv_count = csv_counts[table_name]
            verification[table_name] = {
                "csv_rows": csv_count,
                "db_rows": db_count,
                "matched": db_count == csv_count,
            }
    return verification


def print_verification_report(
    verification: dict[str, dict[str, int | bool]]
) -> bool:
    """Print row-count verification table and return True if all tables match."""
    print("=" * 68)
    print("POSTGRESQL STAR SCHEMA LOAD & ROW-COUNT VERIFICATION")
    print("=" * 68)
    print(f"{'Table':<22} {'CSV Rows':>12} {'DB Rows':>12} {'Status':>10}")
    print("-" * 68)
    all_ok = True
    for table_name, stats in verification.items():
        status = "OK" if stats["matched"] else "MISMATCH"
        if not stats["matched"]:
            all_ok = False
        print(
            f"{table_name:<22} {stats['csv_rows']:>12,} {stats['db_rows']:>12,} {status:>10}"
        )
    print("=" * 68)
    return all_ok


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply PostgreSQL Star Schema DDL and bulk-load processed CSVs."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data/processed"),
        help="Directory containing processed Star Schema CSVs (default: data/processed).",
    )
    parser.add_argument(
        "--schema-sql",
        type=Path,
        default=Path("sql/01_schema.sql"),
        help="Path to PostgreSQL Star Schema DDL file (default: sql/01_schema.sql).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional explicit path to .env file.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    engine = build_engine_from_env(args.env_file)
    try:
        print(f"Applying schema from: {args.schema_sql}")
        apply_schema(engine, args.schema_sql)

        print(f"Bulk-loading CSVs from: {args.data_dir}")
        verification = load_star_schema(engine, args.data_dir)
        all_ok = print_verification_report(verification)
        return 0 if all_ok else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
