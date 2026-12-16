
"""
Bank Statement vs Invoice Reconciliation
Module: ingest.py

Purpose:
    Extract invoice records and bank transactions
    from the actual source CSV files.

Source files:
    data/invoices.csv
    data/bank_transactions.csv
"""

from pathlib import Path
import logging
import pandas as pd


# ==================================================
# 1. PROJECT PATHS
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = PROJECT_ROOT / "data"

INVOICE_FILE = DATA_DIR / "invoices.csv"
BANK_FILE = DATA_DIR / "bank_transactions.csv"


# ==================================================
# 2. LOGGING
# ==================================================

logger = logging.getLogger(__name__)


# ==================================================
# 3. REQUIRED SOURCE COLUMNS
# ==================================================

INVOICE_COLUMNS = {
    "invoice_id",
    "vendor_id",
    "vendor_name",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax_amount",
    "total_amount",
    "po_number",
    "cost_center",
    "description",
    "invoice_status"
}

BANK_COLUMNS = {
    "transaction_id",
    "transaction_date",
    "direction",
    "amount",
    "currency",
    "counterparty_name",
    "counterparty_account",
    "reference",
    "payment_method",
    "bank_account",
    "description"
}


# ==================================================
# 4. COMMON CSV READER
# ==================================================

def read_csv_file(file_path):

    if not file_path.exists():
        raise FileNotFoundError(
            f"Source file not found: {file_path}"
        )

    try:

        df = pd.read_csv(
            file_path,
            encoding="utf-8-sig"
        )

        df.columns = (
            df.columns
            .str.strip()
            .str.lower()
        )

        logger.info(
            "Extracted %s records from %s",
            len(df),
            file_path.name
        )

        if df.empty:
            raise ValueError(
                f"Source file is empty: {file_path.name}"
            )

        return df

    except Exception:

        logger.exception(
            "Failed to extract %s",
            file_path.name
        )

        raise


# ==================================================
# 5. EXTRACT INVOICES
# ==================================================

def extract_invoices():

    logger.info("Starting invoice extraction")

    df = read_csv_file(INVOICE_FILE)

    missing_columns = (
        INVOICE_COLUMNS - set(df.columns)
    )

    if missing_columns:

        raise ValueError(
            "Invoice dataset missing columns: "
            f"{sorted(missing_columns)}"
        )

    # Preserve the source column structure.

    df = df[
        list(INVOICE_COLUMNS)
    ].copy()

    logger.info(
        "Invoice extraction completed: %s records",
        len(df)
    )

    return df


# ==================================================
# 6. EXTRACT BANK TRANSACTIONS
# ==================================================

def extract_bank_transactions():

    logger.info("Starting bank transaction extraction")

    df = read_csv_file(BANK_FILE)

    missing_columns = (
        BANK_COLUMNS - set(df.columns)
    )

    if missing_columns:

        raise ValueError(
            "Bank dataset missing columns: "
            f"{sorted(missing_columns)}"
        )

    # Preserve the source column structure.

    df = df[
        [
            "transaction_id",
            "transaction_date",
            "direction",
            "amount",
            "currency",
            "counterparty_name",
            "counterparty_account",
            "reference",
            "payment_method",
            "bank_account",
            "description"
        ]
    ].copy()

    logger.info(
        "Bank transaction extraction completed: %s records",
        len(df)
    )

    return df


# ==================================================
# 7. EXTRACT ALL SOURCE DATA
# ==================================================

def extract_all_data():

    logger.info("=" * 55)
    logger.info("STARTING FINANCIAL DATA EXTRACTION")
    logger.info("=" * 55)

    invoices = extract_invoices()

    bank_transactions = extract_bank_transactions()

    logger.info("-" * 55)
    logger.info("EXTRACTION SUMMARY")
    logger.info("Invoices: %s", len(invoices))
    logger.info(
        "Bank transactions: %s",
        len(bank_transactions)
    )
    logger.info("=" * 55)

    return {
        "invoices": invoices,
        "bank_transactions": bank_transactions
    }


# ==================================================
# 8. STANDALONE EXECUTION
# ==================================================

if __name__ == "__main__":

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )

    extracted_data = extract_all_data()

    print("\nINVOICE PREVIEW")

    print(
        extracted_data["invoices"].head()
    )

    print("\nBANK TRANSACTION PREVIEW")

    print(
        extracted_data["bank_transactions"].head()
    )
