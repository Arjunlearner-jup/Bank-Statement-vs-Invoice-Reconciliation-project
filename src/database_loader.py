"""MySQL loader for Bank Statement vs Invoice Reconciliation.

Loads seven datasets into bank_invoice while preserving the existing
vendors, invoices, bank_transactions and etl_load_audit tables.

Default input locations are data/processed/<filename>. Set the corresponding
BANK_INVOICE_*_FILE environment variable to override a path. Files are also
searched recursively below data/ when the default path is absent.

Install: pip install pandas sqlalchemy pymysql
Run from project root: python -m src.database_loader
"""
from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from getpass import getpass
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import (
    BigInteger, Boolean, Column, Date, DateTime, ForeignKey, Index, Integer,
    MetaData, Numeric, String, Table, Text, create_engine, delete, func,
    insert, text,
)
from sqlalchemy.engine import Engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
PROCESSED_DIR = DATA_DIR / "processed"
DATABASE_NAME = os.getenv("MYSQL_DATABASE", "bank_invoice")
MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD")
BATCH_SIZE = int(os.getenv("MYSQL_BATCH_SIZE", "500"))
LOG = logging.getLogger("database_loader")

# Table name -> (default source filename, environment variable)
SOURCES = {
    "reconciliation_results": ("reconciliation_results.csv", "BANK_INVOICE_RECONCILIATION_RESULTS_FILE"),
    "reconciliation_exceptions": ("reconciliation_exceptions.csv", "BANK_INVOICE_RECONCILIATION_EXCEPTIONS_FILE"),
    "unmatched_bank_debits": ("unmatched_bank_credits.csv", "BANK_INVOICE_UNMATCHED_BANK_FILE"),
    "quarantine_invoices": ("quarantined_invoices.csv", "BANK_INVOICE_QUARANTINE_INVOICES_FILE"),
    "quarantine_bank_transactions": ("quarantined_bank_transactions.csv", "BANK_INVOICE_QUARANTINE_BANK_FILE"),
}

metadata = MetaData()
vendors = Table(
    "vendors", metadata,
    Column("vendor_id", String(50), primary_key=True),
    Column("vendor_name", String(255), nullable=False),
    Column("created_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    mysql_engine="InnoDB", mysql_charset="utf8mb4",
)
invoices = Table(
    "invoices", metadata,
    Column("invoice_id", String(50), primary_key=True),
    Column("vendor_id", String(50), ForeignKey("vendors.vendor_id"), nullable=False),
    Column("invoice_date", Date, nullable=False), Column("due_date", Date, nullable=False),
    Column("currency", String(3), nullable=False),
    Column("subtotal", Numeric(18, 2), nullable=False),
    Column("tax_amount", Numeric(18, 2), nullable=False),
    Column("total_amount", Numeric(18, 2), nullable=False),
    Column("po_number", String(100)), Column("cost_center", String(100)),
    Column("description", Text), Column("invoice_status", String(30), nullable=False),
    Column("loaded_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    Index("idx_invoice_vendor", "vendor_id"), Index("idx_invoice_date", "invoice_date"),
    Index("idx_invoice_due_date", "due_date"), Index("idx_invoice_status", "invoice_status"),
    Index("idx_invoice_currency", "currency"), mysql_engine="InnoDB", mysql_charset="utf8mb4",
)
bank_transactions = Table(
    "bank_transactions", metadata,
    Column("transaction_id", String(50), primary_key=True),
    Column("transaction_date", Date, nullable=False), Column("direction", String(10), nullable=False),
    Column("amount", Numeric(18, 2), nullable=False), Column("signed_amount", Numeric(18, 2), nullable=False),
    Column("credit_amount", Numeric(18, 2), nullable=False), Column("debit_amount", Numeric(18, 2), nullable=False),
    Column("currency", String(3), nullable=False), Column("counterparty_name", String(255), nullable=False),
    Column("counterparty_account", String(100)), Column("reference", String(255)),
    Column("payment_method", String(50)), Column("bank_account", String(100), nullable=False),
    Column("description", Text), Column("transaction_type", String(20)),
    Column("loaded_at", DateTime, nullable=False, server_default=func.current_timestamp()),
    Index("idx_bank_transaction_date", "transaction_date"), Index("idx_bank_reference", "reference"),
    Index("idx_bank_counterparty", "counterparty_name"), Index("idx_bank_currency", "currency"),
    Index("idx_bank_direction", "direction"), mysql_engine="InnoDB", mysql_charset="utf8mb4",
)
etl_load_audit = Table(
    "etl_load_audit", metadata,
    Column("load_id", BigInteger, primary_key=True, autoincrement=True),
    Column("load_timestamp", DateTime, nullable=False, server_default=func.current_timestamp()),
    Column("vendor_count", Integer, nullable=False), Column("invoice_count", Integer, nullable=False),
    Column("transaction_count", Integer, nullable=False), Column("load_status", String(20), nullable=False),
    mysql_engine="InnoDB", mysql_charset="utf8mb4",
)

BASE_REQUIRED = {
    "clean_invoices": ["invoice_id", "vendor_id", "vendor_name", "invoice_date", "due_date", "currency", "subtotal", "tax_amount", "total_amount", "po_number", "cost_center", "description", "invoice_status"],
    "clean_bank_transactions": ["transaction_id", "transaction_date", "direction", "amount", "currency", "counterparty_name", "counterparty_account", "reference", "payment_method", "bank_account", "description", "signed_amount", "credit_amount", "debit_amount", "transaction_type"],
}


def password_value() -> str:
    return MYSQL_PASSWORD if MYSQL_PASSWORD is not None else getpass("MySQL password for " + MYSQL_USER + "@" + MYSQL_HOST + ": ")


def make_engine(password: str, database: str | None = None) -> Engine:
    from sqlalchemy.engine import URL
    url = URL.create("mysql+pymysql", username=MYSQL_USER, password=password,
                     host=MYSQL_HOST, port=MYSQL_PORT, database=database,
                     query={"charset": "utf8mb4"})
    return create_engine(url, pool_pre_ping=True, pool_recycle=3600, future=True)


def safe_database_name() -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", DATABASE_NAME):
        raise ValueError("MYSQL_DATABASE must contain only letters, numbers and underscores")
    return DATABASE_NAME


def locate_file(filename: str, env_name: str | None = None) -> Path:
    configured = os.getenv(env_name) if env_name else None
    if configured:
        path = Path(configured).expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        if not path.is_file():
            raise FileNotFoundError(f"Configured input file not found: {path}")
        return path
    preferred = PROCESSED_DIR / filename
    if preferred.is_file():
        return preferred
    matches = [p for p in DATA_DIR.rglob(filename) if p.is_file()] if DATA_DIR.exists() else []
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise RuntimeError(f"Multiple files named {filename} found: {matches}. Set the relevant environment variable.")
    raise FileNotFoundError(f"Could not find {filename}. Expected {preferred} or a unique copy under {DATA_DIR}.")


def read_csv(path: Path, label: str, required: list[str] | None = None) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig", dtype={"counterparty_account": "string"})
    df.columns = df.columns.str.strip().str.lower()
    if required:
        missing = sorted(set(required) - set(df.columns))
        if missing:
            raise ValueError(f"{label} missing required columns {missing}; found {list(df.columns)}")
    if df.empty:
        raise ValueError(f"{label} contains no rows: {path}")
    LOG.info("Read %-34s %6d rows from %s", label, len(df), path)
    return df


def as_null(value: Any) -> Any:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, str):
        value = value.strip()
        return value if value else None
    return value


def as_date(value: Any, field: str) -> date | None:
    value = as_null(value)
    if value is None:
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        raise ValueError(f"Invalid date in {field}: {value!r}")
    return parsed.date()


def as_decimal(value: Any, field: str) -> Decimal | None:
    value = as_null(value)
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid numeric value in {field}: {value!r}") from exc


def clean_scalar(value: Any, column: str) -> Any:
    value = as_null(value)
    if value is None:
        return None
    if column.endswith("_date") or column in {"analysis_date", "first_payment_date", "last_payment_date"}:
        return as_date(value, column)
    if isinstance(value, (bool,)):
        return bool(value)
    if column.endswith("_flag") or column in {"split_payment_flag", "potential_duplicate_flag"}:
        if isinstance(value, str):
            return value.strip().lower() in {"true", "1", "yes", "y"}
        return bool(value)
    if column in {"invoice_amount", "bank_paid_amount", "difference", "outstanding_balance", "overpayment_amount", "amount", "signed_amount", "credit_amount", "debit_amount", "subtotal", "tax_amount", "total_amount"}:
        return as_decimal(value, column)
    if column.startswith("days_") or column == "matched_transaction_count":
        return int(float(value))
    return value


def dataframe_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    records = []
    for row in df.to_dict(orient="records"):
        records.append({str(k): clean_scalar(v, str(k)) for k, v in row.items()})
    return records


def infer_sql_type(series: pd.Series, column: str):
    nonnull = series.dropna()
    if column.endswith("_date") or column in {"analysis_date", "first_payment_date", "last_payment_date"}:
        return Date()
    if column.endswith("_flag") or column in {"split_payment_flag", "potential_duplicate_flag"}:
        return Boolean()
    if column.startswith("days_") or column == "matched_transaction_count":
        return Integer()
    if column in {"invoice_amount", "bank_paid_amount", "difference", "outstanding_balance", "overpayment_amount", "amount", "signed_amount", "credit_amount", "debit_amount", "subtotal", "tax_amount", "total_amount"}:
        return Numeric(18, 2)
    if pd.api.types.is_bool_dtype(series):
        return Boolean()
    if pd.api.types.is_integer_dtype(series):
        return BigInteger()
    if pd.api.types.is_float_dtype(series):
        return Numeric(20, 6)
    max_len = int(nonnull.astype(str).str.len().max()) if not nonnull.empty else 0
    if max_len > 2000 or column in {"description", "exception_flags", "exception_reason", "bank_transaction_amounts", "bank_transaction_ids", "bank_transaction_dates", "bank_counterparty_names", "bank_accounts", "payment_references", "payment_methods", "mismatched_currency_transaction_ids"}:
        return Text()
    return String(max(50, min(max_len + 20, 1000)))


def build_dynamic_table(name: str, df: pd.DataFrame) -> Table:
    """Create a typed table from a CSV schema; identifiers become primary keys."""
    columns = []
    pk = {"reconciliation_results": "invoice_id", "reconciliation_exceptions": "invoice_id",
          "unmatched_bank_debits": "transaction_id", "quarantine_invoices": "invoice_id",
          "quarantine_bank_transactions": "transaction_id"}[name]
    if pk not in df.columns:
        raise ValueError(f"{name} requires primary-key column {pk}")
    if df[pk].isna().any() or df[pk].astype(str).duplicated().any():
        raise ValueError(f"{name}.{pk} contains null or duplicate primary keys")
    for col in df.columns:
        col_type = infer_sql_type(df[col], col)
        columns.append(Column(col, col_type, primary_key=(col == pk), nullable=(col != pk)))
    columns.append(Column("loaded_at", DateTime, nullable=False, server_default=func.current_timestamp()))
    return Table(name, metadata, *columns, mysql_engine="InnoDB", mysql_charset="utf8mb4")


def prepare_invoice_rows(df: pd.DataFrame) -> list[dict]:
    rows = dataframe_records(df)
    for r in rows:
        r["invoice_id"] = str(r["invoice_id"]).strip()
        r["vendor_id"] = str(r["vendor_id"]).strip()
        r["currency"] = str(r["currency"]).strip().upper()
        r["invoice_status"] = str(r["invoice_status"]).strip().upper()
        for c in ("subtotal", "tax_amount", "total_amount"):
            r[c] = as_decimal(r[c], c)
        for c in ("invoice_date", "due_date"):
            r[c] = as_date(r[c], c)
    return rows


def prepare_bank_rows(df: pd.DataFrame) -> list[dict]:
    rows = dataframe_records(df)
    for r in rows:
        r["transaction_id"] = str(r["transaction_id"]).strip()
        r["currency"] = str(r["currency"]).strip().upper()
        r["direction"] = str(r["direction"]).strip().upper()
        for c in ("amount", "signed_amount", "credit_amount", "debit_amount"):
            r[c] = as_decimal(r[c], c)
        r["transaction_date"] = as_date(r["transaction_date"], "transaction_date")
    return rows


def prepare_vendor_rows(invoice_df: pd.DataFrame) -> list[dict]:
    v = invoice_df[["vendor_id", "vendor_name"]].drop_duplicates()
    conflicts = v.groupby("vendor_id")["vendor_name"].nunique()
    conflicts = conflicts[conflicts > 1]
    if not conflicts.empty:
        raise ValueError(f"Vendor IDs map to multiple names: {conflicts.index.tolist()[:20]}")
    return [{"vendor_id": str(r.vendor_id).strip(), "vendor_name": str(r.vendor_name).strip()}
            for r in v.drop_duplicates("vendor_id").itertuples(index=False)]


def insert_batches(conn, table: Table, rows: list[dict]) -> int:
    for start in range(0, len(rows), BATCH_SIZE):
        conn.execute(insert(table), rows[start:start + BATCH_SIZE])
    return len(rows)


def main() -> None:
    if BATCH_SIZE < 1:
        raise ValueError("MYSQL_BATCH_SIZE must be a positive integer")
    db_name = safe_database_name()
    invoice_path = locate_file("clean_invoices.csv", "BANK_INVOICE_CLEAN_INVOICES_FILE")
    bank_path = locate_file("clean_bank_transactions.csv", "BANK_INVOICE_CLEAN_BANK_FILE")
    invoice_df = read_csv(invoice_path, "clean invoices", BASE_REQUIRED["clean_invoices"])
    bank_df = read_csv(bank_path, "clean bank transactions", BASE_REQUIRED["clean_bank_transactions"])

    extra_frames: dict[str, pd.DataFrame] = {}
    for table_name, (filename, env_name) in SOURCES.items():
        path = locate_file(filename, env_name)
        extra_frames[table_name] = read_csv(path, table_name)

    # Build and validate every row before touching MySQL.
    vendor_rows = prepare_vendor_rows(invoice_df)
    invoice_rows = prepare_invoice_rows(invoice_df)
    bank_rows = prepare_bank_rows(bank_df)
    extra_rows = {name: dataframe_records(df) for name, df in extra_frames.items()}
    dynamic_tables = {name: build_dynamic_table(name, df) for name, df in extra_frames.items()}

    password = password_value()
    server_engine = make_engine(password)
    db_engine = None
    try:
        with server_engine.begin() as conn:
            conn.execute(text(f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
        db_engine = make_engine(password, db_name)
        # create_all only creates missing tables; it does not drop or rewrite existing schema.
        metadata.create_all(db_engine)

        # All seven datasets are refreshed atomically. Audit history is retained.
        with db_engine.begin() as conn:
            # Clear dependent tables first, then operational tables.
            for name in SOURCES:
                conn.execute(delete(dynamic_tables[name]))
            conn.execute(delete(invoices))
            conn.execute(delete(bank_transactions))
            conn.execute(delete(vendors))

            vendor_count = insert_batches(conn, vendors, vendor_rows)
            invoice_count = insert_batches(conn, invoices, invoice_rows)
            bank_count = insert_batches(conn, bank_transactions, bank_rows)
            extra_counts = {name: insert_batches(conn, dynamic_tables[name], rows)
                            for name, rows in extra_rows.items()}
            conn.execute(insert(etl_load_audit).values(
                vendor_count=vendor_count, invoice_count=invoice_count,
                transaction_count=bank_count, load_status="SUCCESS"))

        # Post-commit count verification.
        with db_engine.connect() as conn:
            counts = {"vendors": conn.execute(text("SELECT COUNT(*) FROM vendors")).scalar_one(),
                      "invoices": conn.execute(text("SELECT COUNT(*) FROM invoices")).scalar_one(),
                      "bank_transactions": conn.execute(text("SELECT COUNT(*) FROM bank_transactions")).scalar_one()}
            for name in SOURCES:
                counts[name] = conn.execute(text(f"SELECT COUNT(*) FROM `{name}`")).scalar_one()
            audit_count = conn.execute(text("SELECT COUNT(*) FROM etl_load_audit")).scalar_one()
        expected = {"vendors": len(vendor_rows), "invoices": len(invoice_rows),
                    "bank_transactions": len(bank_rows), **{k: len(v) for k, v in extra_rows.items()}}
        if counts != expected:
            raise RuntimeError(f"Post-load count validation failed. Expected {expected}; found {counts}")

        print("\n========== MYSQL LOAD SUMMARY ==========")
        print(f"Database: {db_name}")
        for name, count in counts.items():
            print(f"{name}: {count:,}")
        print(f"ETL audit records retained: {audit_count:,}")
        print("Load status: SUCCESS")
        print("=======================================")
    finally:
        if db_engine is not None:
            db_engine.dispose()
        server_engine.dispose()



def run_database_loader():
    """Entry point used by main.py to execute the MySQL loading stage."""
    main()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )
    main()
