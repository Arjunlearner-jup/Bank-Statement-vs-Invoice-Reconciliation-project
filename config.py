"""
Central configuration for the Bank Statement vs Invoice Reconciliation project.

Keep credentials out of source control. Set MYSQL_PASSWORD in your PowerShell
session, or create a local .env file (and add .env to .gitignore).
"""

from __future__ import annotations

import os
from pathlib import Path


# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------

# This file is expected to live in: project_root/src/config.py
PROJECT_ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = PROJECT_ROOT / "data"
PROCESSED_DIR = DATA_DIR / "processed"
QUARANTINE_DIR = DATA_DIR / "quarantine"

INVOICES_SOURCE_FILE = DATA_DIR / "invoices.csv"
BANK_TRANSACTIONS_SOURCE_FILE = DATA_DIR / "bank_transactions.csv"

CLEAN_INVOICES_FILE = PROCESSED_DIR / "clean_invoices.csv"
CLEAN_BANK_TRANSACTIONS_FILE = PROCESSED_DIR / "clean_bank_transactions.csv"

QUARANTINED_INVOICES_FILE = QUARANTINE_DIR / "quarantined_invoices.csv"
QUARANTINED_BANK_TRANSACTIONS_FILE = (
    QUARANTINE_DIR / "quarantined_bank_transactions.csv"
)


# ---------------------------------------------------------------------------
# MySQL connection settings
# ---------------------------------------------------------------------------

MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD")  # Never hard-code your password.
MYSQL_DATABASE = os.getenv(
    "MYSQL_DATABASE",
    "bank_invoice_reconciliation",
)

# SQLAlchemy / PyMySQL connection settings
MYSQL_DRIVER = "mysql+pymysql"


# ---------------------------------------------------------------------------
# ETL settings
# ---------------------------------------------------------------------------

DB_BATCH_SIZE = int(os.getenv("DB_BATCH_SIZE", "500"))
CSV_ENCODING = os.getenv("CSV_ENCODING", "utf-8-sig")


def validate_configuration(*, require_password: bool = False) -> None:
    """Check configuration values before the ETL/database load starts."""
    if not MYSQL_HOST.strip():
        raise ValueError("MYSQL_HOST cannot be empty.")

    if not 1 <= MYSQL_PORT <= 65535:
        raise ValueError("MYSQL_PORT must be between 1 and 65535.")

    if not MYSQL_USER.strip():
        raise ValueError("MYSQL_USER cannot be empty.")

    if not MYSQL_DATABASE.strip():
        raise ValueError("MYSQL_DATABASE cannot be empty.")

    if DB_BATCH_SIZE < 1:
        raise ValueError("DB_BATCH_SIZE must be at least 1.")

    if require_password and not MYSQL_PASSWORD:
        raise ValueError(
            "MYSQL_PASSWORD is not set. Set it in PowerShell before running "
            "the database loader."
        )


def ensure_project_directories() -> None:
    """Create the expected data output folders if they do not exist."""
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
    print("Project root:", PROJECT_ROOT)
    print("Clean invoices file:", CLEAN_INVOICES_FILE)
    print("Clean bank transactions file:", CLEAN_BANK_TRANSACTIONS_FILE)
    print("MySQL host:", MYSQL_HOST)
    print("MySQL port:", MYSQL_PORT)
    print("MySQL user:", MYSQL_USER)
    print("MySQL database:", MYSQL_DATABASE)
    print("MySQL password configured:", bool(MYSQL_PASSWORD))
    validate_configuration()
