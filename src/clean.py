
"""
Bank Statement vs Invoice Reconciliation
Module: clean.py

Purpose:
    Validate, clean, transform and quarantine
    invoice records and bank transactions.

Inputs:
    data/invoices.csv
    data/bank_transactions.csv

Outputs:
    data/processed/clean_invoices.csv
    data/processed/clean_bank_transactions.csv

    data/quarantine/quarantined_invoices.csv
    data/quarantine/quarantined_bank_transactions.csv
"""

import logging
from pathlib import Path

import pandas as pd


# ==================================================
# 1. PROJECT CONFIGURATION
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = PROJECT_ROOT / "data"

PROCESSED_DIR = DATA_DIR / "processed"

QUARANTINE_DIR = DATA_DIR / "quarantine"

INVOICE_FILE = DATA_DIR / "invoices.csv"

BANK_FILE = DATA_DIR / "bank_transactions.csv"

CLEAN_INVOICE_FILE = (
    PROCESSED_DIR / "clean_invoices.csv"
)

CLEAN_BANK_FILE = (
    PROCESSED_DIR / "clean_bank_transactions.csv"
)

QUARANTINE_INVOICE_FILE = (
    QUARANTINE_DIR / "quarantined_invoices.csv"
)

QUARANTINE_BANK_FILE = (
    QUARANTINE_DIR / "quarantined_bank_transactions.csv"
)


# ==================================================
# 2. VALIDATION CONFIGURATION
# ==================================================

VALID_STATUSES = {
    "PAID",
    "OPEN",
    "REVIEW"
}

VALID_DIRECTIONS = {
    "DEBIT",
    "CREDIT"
}

VALID_CURRENCIES = {
    "USD",
    "GBP",
    "EUR",
    "LKR"
}

VALID_PAYMENT_METHODS = {
    "ACH",
    "WIRE",
    "BANK_TRANSFER",
    "CHEQUE",
    "CARD",
    "DIRECT_DEBIT"
}

BALANCE_TOLERANCE = 0.01

logger = logging.getLogger(__name__)


# ==================================================
# 3. COMMON FILE VALIDATION
# ==================================================

def check_source_file(file_path):

    if not file_path.exists():

        raise FileNotFoundError(
            f"Source file not found: {file_path}"
        )


def add_reason(df, condition, message):

    df.loc[
        condition,
        "quarantine_reason"
    ] += message + "; "


# ==================================================
# 4. INVOICE CLEANING
# ==================================================

def clean_invoices():

    logger.info("Starting invoice cleaning")

    check_source_file(INVOICE_FILE)

    df = pd.read_csv(
        INVOICE_FILE,
        encoding="utf-8-sig"
    )

    df.columns = (
        df.columns.str.strip().str.lower()
    )

    original_count = len(df)

    required_columns = [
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
    ]

    missing_columns = (
        set(required_columns) - set(df.columns)
    )

    if missing_columns:

        raise ValueError(
            "Missing invoice columns: "
            f"{sorted(missing_columns)}"
        )

    df = df[required_columns].copy()

    df["quarantine_reason"] = ""

    # --------------------------------------------------
    # A. CLEAN TEXT FIELDS
    # --------------------------------------------------

    text_columns = [
        "invoice_id",
        "vendor_id",
        "vendor_name",
        "currency",
        "po_number",
        "cost_center",
        "description",
        "invoice_status"
    ]

    for column in text_columns:

        df[column] = (
            df[column]
            .astype("string")
            .str.strip()
        )

    df["invoice_id"] = (
        df["invoice_id"].str.upper()
    )

    df["vendor_id"] = (
        df["vendor_id"].str.upper()
    )

    df["currency"] = (
        df["currency"].str.upper()
    )

    df["invoice_status"] = (
        df["invoice_status"].str.upper()
    )

    # --------------------------------------------------
    # B. VALIDATE INVOICE ID
    # --------------------------------------------------

    invalid_id = (
        df["invoice_id"].isna()
        | df["invoice_id"].eq("")
    )

    add_reason(
        df,
        invalid_id,
        "Missing invoice ID"
    )

    duplicate_id = (
        df["invoice_id"].notna()
        & df["invoice_id"].duplicated(keep=False)
    )

    add_reason(
        df,
        duplicate_id,
        "Duplicate invoice ID"
    )

    # --------------------------------------------------
    # C. VALIDATE VENDOR
    # --------------------------------------------------

    invalid_vendor = (
        df["vendor_id"].isna()
        | df["vendor_id"].eq("")
        | df["vendor_name"].isna()
        | df["vendor_name"].eq("")
    )

    add_reason(
        df,
        invalid_vendor,
        "Missing vendor information"
    )

    # --------------------------------------------------
    # D. VALIDATE INVOICE DATES
    # --------------------------------------------------

    df["invoice_date"] = pd.to_datetime(
        df["invoice_date"],
        errors="coerce"
    )

    df["due_date"] = pd.to_datetime(
        df["due_date"],
        errors="coerce"
    )

    invalid_invoice_date = (
        df["invoice_date"].isna()
    )

    add_reason(
        df,
        invalid_invoice_date,
        "Invalid invoice date"
    )

    invalid_due_date = (
        df["due_date"].isna()
    )

    add_reason(
        df,
        invalid_due_date,
        "Invalid due date"
    )

    invalid_date_order = (
        df["invoice_date"].notna()
        & df["due_date"].notna()
        & (
            df["due_date"] < df["invoice_date"]
        )
    )

    add_reason(
        df,
        invalid_date_order,
        "Due date before invoice date"
    )

    # --------------------------------------------------
    # E. VALIDATE CURRENCY
    # --------------------------------------------------

    invalid_currency = (
        ~df["currency"].isin(VALID_CURRENCIES)
    )

    add_reason(
        df,
        invalid_currency,
        "Invalid currency"
    )

    # --------------------------------------------------
    # F. VALIDATE FINANCIAL AMOUNTS
    # --------------------------------------------------

    amount_columns = [
        "subtotal",
        "tax_amount",
        "total_amount"
    ]

    for column in amount_columns:

        df[column] = pd.to_numeric(
            df[column],
            errors="coerce"
        )

    invalid_amount = (
        df[amount_columns].isna().any(axis=1)
        | (df[amount_columns] < 0).any(axis=1)
    )

    add_reason(
        df,
        invalid_amount,
        "Invalid or negative invoice amount"
    )

    invalid_total = (
        df[amount_columns].notna().all(axis=1)
        & (
            (
                df["subtotal"]
                + df["tax_amount"]
                - df["total_amount"]
            ).abs() > BALANCE_TOLERANCE
        )
    )

    add_reason(
        df,
        invalid_total,
        "Invoice total calculation mismatch"
    )

    invalid_zero_total = (
        df["total_amount"].notna()
        & (df["total_amount"] <= 0)
    )

    add_reason(
        df,
        invalid_zero_total,
        "Non-positive invoice total"
    )

    # --------------------------------------------------
    # G. VALIDATE INVOICE STATUS
    # --------------------------------------------------

    invalid_status = (
        ~df["invoice_status"].isin(VALID_STATUSES)
    )

    add_reason(
        df,
        invalid_status,
        "Invalid invoice status"
    )

    # --------------------------------------------------
    # H. SEPARATE CLEAN AND QUARANTINE
    # --------------------------------------------------

    invalid_records = (
        df["quarantine_reason"] != ""
    )

    clean_df = df.loc[
        ~invalid_records
    ].copy()

    quarantine_df = df.loc[
        invalid_records
    ].copy()

    # --------------------------------------------------
    # I. STANDARDISE CLEAN RECORDS
    # --------------------------------------------------

    clean_df["vendor_name"] = (
        clean_df["vendor_name"].str.title()
    )

    clean_df["invoice_date"] = (
        clean_df["invoice_date"].dt.strftime("%Y-%m-%d")
    )

    clean_df["due_date"] = (
        clean_df["due_date"].dt.strftime("%Y-%m-%d")
    )

    for column in amount_columns:

        clean_df[column] = (
            clean_df[column].round(2)
        )

    clean_df = clean_df.drop(
        columns=["quarantine_reason"]
    )

    logger.info(
        "Invoice cleaning: %s raw, %s clean, %s quarantined",
        original_count,
        len(clean_df),
        len(quarantine_df)
    )

    return clean_df, quarantine_df


# ==================================================
# 5. BANK TRANSACTION CLEANING
# ==================================================

def clean_bank_transactions():

    logger.info("Starting bank transaction cleaning")

    check_source_file(BANK_FILE)

    df = pd.read_csv(
        BANK_FILE,
        encoding="utf-8-sig"
    )

    df.columns = (
        df.columns.str.strip().str.lower()
    )

    original_count = len(df)

    required_columns = [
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

    missing_columns = (
        set(required_columns) - set(df.columns)
    )

    if missing_columns:

        raise ValueError(
            "Missing bank transaction columns: "
            f"{sorted(missing_columns)}"
        )

    df = df[required_columns].copy()

    df["quarantine_reason"] = ""

    # --------------------------------------------------
    # A. CLEAN TEXT FIELDS
    # --------------------------------------------------

    text_columns = [
        "transaction_id",
        "direction",
        "currency",
        "counterparty_name",
        "reference",
        "payment_method",
        "bank_account",
        "description"
    ]

    for column in text_columns:

        df[column] = (
            df[column]
            .astype("string")
            .str.strip()
        )

    df["transaction_id"] = (
        df["transaction_id"].str.upper()
    )

    df["direction"] = (
        df["direction"].str.upper()
    )

    df["currency"] = (
        df["currency"].str.upper()
    )

    df["payment_method"] = (
        df["payment_method"].str.upper()
    )

    # --------------------------------------------------
    # B. VALIDATE TRANSACTION ID
    # --------------------------------------------------

    invalid_id = (
        df["transaction_id"].isna()
        | df["transaction_id"].eq("")
    )

    add_reason(
        df,
        invalid_id,
        "Missing transaction ID"
    )

    duplicate_id = (
        df["transaction_id"].notna()
        & df["transaction_id"].duplicated(keep=False)
    )

    add_reason(
        df,
        duplicate_id,
        "Duplicate transaction ID"
    )

    # --------------------------------------------------
    # C. VALIDATE TRANSACTION DATE
    # --------------------------------------------------

    df["transaction_date"] = pd.to_datetime(
        df["transaction_date"],
        errors="coerce"
    )

    invalid_date = (
        df["transaction_date"].isna()
    )

    add_reason(
        df,
        invalid_date,
        "Invalid transaction date"
    )

    # --------------------------------------------------
    # D. VALIDATE DIRECTION
    # --------------------------------------------------

    invalid_direction = (
        ~df["direction"].isin(VALID_DIRECTIONS)
    )

    add_reason(
        df,
        invalid_direction,
        "Invalid transaction direction"
    )

    # --------------------------------------------------
    # E. VALIDATE AMOUNT
    # --------------------------------------------------

    df["amount"] = pd.to_numeric(
        df["amount"],
        errors="coerce"
    )

    invalid_amount = (
        df["amount"].isna()
        | (df["amount"] <= 0)
    )

    add_reason(
        df,
        invalid_amount,
        "Invalid or non-positive transaction amount"
    )

    # --------------------------------------------------
    # F. VALIDATE CURRENCY
    # --------------------------------------------------

    invalid_currency = (
        ~df["currency"].isin(VALID_CURRENCIES)
    )

    add_reason(
        df,
        invalid_currency,
        "Invalid transaction currency"
    )

    # --------------------------------------------------
    # G. VALIDATE COUNTERPARTY
    # --------------------------------------------------

    invalid_counterparty = (
        df["counterparty_name"].isna()
        | df["counterparty_name"].eq("")
    )

    add_reason(
        df,
        invalid_counterparty,
        "Missing counterparty name"
    )

    # --------------------------------------------------
    # H. VALIDATE PAYMENT METHOD
    # --------------------------------------------------

    invalid_method = (
        ~df["payment_method"].isin(
            VALID_PAYMENT_METHODS
        )
    )

    add_reason(
        df,
        invalid_method,
        "Invalid payment method"
    )

    # --------------------------------------------------
    # I. VALIDATE BANK ACCOUNT
    # --------------------------------------------------

    invalid_bank_account = (
        df["bank_account"].isna()
        | df["bank_account"].eq("")
    )

    add_reason(
        df,
        invalid_bank_account,
        "Missing bank account"
    )

    # --------------------------------------------------
    # J. VALIDATE COUNTERPARTY ACCOUNT
    # --------------------------------------------------

    df["counterparty_account"] = (
        df["counterparty_account"]
        .astype("string")
        .str.strip()
    )

    invalid_account = (
        df["counterparty_account"].isna()
        | df["counterparty_account"].eq("")
    )

    add_reason(
        df,
        invalid_account,
        "Missing counterparty account"
    )

    # --------------------------------------------------
    # K. DETECT DUPLICATE TRANSACTIONS
    # --------------------------------------------------

    duplicate_transactions = df.duplicated(
        subset=[
            "transaction_date",
            "direction",
            "amount",
            "currency",
            "counterparty_name",
            "reference"
        ],
        keep=False
    )

    add_reason(
        df,
        duplicate_transactions,
        "Potential duplicate transaction"
    )

    # --------------------------------------------------
    # L. SEPARATE CLEAN AND QUARANTINE
    # --------------------------------------------------

    invalid_records = (
        df["quarantine_reason"] != ""
    )

    clean_df = df.loc[
        ~invalid_records
    ].copy()

    quarantine_df = df.loc[
        invalid_records
    ].copy()

    # --------------------------------------------------
    # M. FINANCIAL TRANSFORMATIONS
    # --------------------------------------------------

    clean_df["amount"] = (
        clean_df["amount"].round(2)
    )

    # Debit = money leaving the bank.
    # Credit = money entering the bank.

    clean_df["signed_amount"] = (
        clean_df["amount"].where(
            clean_df["direction"] == "CREDIT",
            -clean_df["amount"]
        )
    )

    clean_df["credit_amount"] = (
        clean_df["amount"].where(
            clean_df["direction"] == "CREDIT",
            0
        )
    )

    clean_df["debit_amount"] = (
        clean_df["amount"].where(
            clean_df["direction"] == "DEBIT",
            0
        )
    )

    clean_df["transaction_type"] = (
        clean_df["direction"]
    )

    clean_df["transaction_date"] = (
        clean_df["transaction_date"]
        .dt.strftime("%Y-%m-%d")
    )

    clean_df["counterparty_name"] = (
        clean_df["counterparty_name"].str.title()
    )

    clean_df = clean_df.drop(
        columns=["quarantine_reason"]
    )

    logger.info(
        "Bank cleaning: %s raw, %s clean, %s quarantined",
        original_count,
        len(clean_df),
        len(quarantine_df)
    )

    return clean_df, quarantine_df


# ==================================================
# 6. SAVE CLEAN AND QUARANTINED DATA
# ==================================================

def save_outputs(
    clean_invoice_df,
    invoice_quarantine_df,
    clean_bank_df,
    bank_quarantine_df
):

    PROCESSED_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    QUARANTINE_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    clean_invoice_df.to_csv(
        CLEAN_INVOICE_FILE,
        index=False
    )

    invoice_quarantine_df.to_csv(
        QUARANTINE_INVOICE_FILE,
        index=False
    )

    clean_bank_df.to_csv(
        CLEAN_BANK_FILE,
        index=False
    )

    bank_quarantine_df.to_csv(
        QUARANTINE_BANK_FILE,
        index=False
    )

    logger.info("Cleaning outputs saved successfully")


# ==================================================
# 7. COMPLETE CLEANING PIPELINE
# ==================================================

def run_cleaning_pipeline():

    logger.info("=" * 60)
    logger.info("STARTING FINANCIAL DATA CLEANING")
    logger.info("=" * 60)

    clean_invoice_df, invoice_quarantine_df = (
        clean_invoices()
    )

    clean_bank_df, bank_quarantine_df = (
        clean_bank_transactions()
    )

    save_outputs(
        clean_invoice_df,
        invoice_quarantine_df,
        clean_bank_df,
        bank_quarantine_df
    )

    # --------------------------------------------------
    # FINAL SUMMARY
    # --------------------------------------------------

    print("\n========== FINANCIAL CLEANING SUMMARY ==========")

    print(
        f"Raw invoices: "
        f"{len(clean_invoice_df) + len(invoice_quarantine_df)}"
    )

    print(
        f"Clean invoices: {len(clean_invoice_df)}"
    )

    print(
        f"Quarantined invoices: {len(invoice_quarantine_df)}"
    )

    print()

    print(
        f"Raw bank transactions: "
        f"{len(clean_bank_df) + len(bank_quarantine_df)}"
    )

    print(
        f"Clean bank transactions: {len(clean_bank_df)}"
    )

    print(
        f"Quarantined bank transactions: {len(bank_quarantine_df)}"
    )

    print("\nINVOICE PREVIEW")

    print(clean_invoice_df.head())

    print("\nBANK TRANSACTION PREVIEW")

    print(clean_bank_df.head())

    print("\n================================================")

    logger.info("FINANCIAL DATA CLEANING COMPLETED")

    return {
        "clean_invoices": clean_invoice_df,
        "invoice_quarantine": invoice_quarantine_df,
        "clean_bank_transactions": clean_bank_df,
        "bank_quarantine": bank_quarantine_df
    }


# ==================================================
# 8. MAIN EXECUTION
# ==================================================

if __name__ == "__main__":

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s"
    )

    run_cleaning_pipeline()
