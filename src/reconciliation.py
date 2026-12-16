import logging
import re
from datetime import date
from pathlib import Path

import pandas as pd

# ==================================================
# 1. PROJECT CONFIGURATION
# ==================================================

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROCESSED_DIR = PROJECT_ROOT / "data" / "processed"
RECONCILIATION_DIR = PROJECT_ROOT / "data" / "reconciliation"

INVOICE_FILE = PROCESSED_DIR / "clean_invoices.csv"
BANK_FILE = PROCESSED_DIR / "clean_bank_transactions.csv"

RESULT_FILE = RECONCILIATION_DIR / "reconciliation_results.csv"

# Kept for compatibility with the existing project.
# Despite the legacy filename, this file contains unmatched bank DEBITS.
UNMATCHED_BANK_FILE = RECONCILIATION_DIR / "unmatched_bank_credits.csv"

EXCEPTIONS_FILE = RECONCILIATION_DIR / "reconciliation_exceptions.csv"

AMOUNT_TOLERANCE = 0.01
ANALYSIS_DATE = pd.Timestamp(date.today())

logger = logging.getLogger(__name__)


# ==================================================
# 2. REFERENCE AND TEXT NORMALISATION
# ==================================================

def normalise_reference(value):
    """Return a consistently formatted reference for matching."""
    if pd.isna(value):
        return None

    value = str(value).strip().upper()

    if not value or value in {"NAN", "NONE", "<NA>"}:
        return None

    if re.fullmatch(r"\d+\.0+", value):
        value = value.split(".", 1)[0]

    return value


def base_invoice_reference(value):
    """
    Remove a terminal instalment suffix such as -P1 or -P2.

    Examples:
        INV-2026-000287-P1 -> INV-2026-000287
        INV-2026-000287-P2 -> INV-2026-000287
        INV-2026-000287    -> INV-2026-000287
    """
    reference = normalise_reference(value)

    if reference is None:
        return None

    return re.sub(r"-P\d+$", "", reference)


def normalise_name(value):
    """Normalise names for a basic vendor/counterparty comparison."""
    if pd.isna(value):
        return ""

    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def joined_unique(series):
    """Join unique nonblank values while preserving their original order."""
    values = []
    seen = set()

    for value in series:
        if pd.isna(value):
            continue

        value = str(value).strip()

        if not value or value.upper() in {"NAN", "NONE", "<NA>"}:
            continue

        if value not in seen:
            values.append(value)
            seen.add(value)

    return " | ".join(values)


# ==================================================
# 3. LOAD AND VALIDATE CLEANED DATA
# ==================================================

def load_clean_data():
    logger.info("Loading cleaned invoice and bank datasets")

    if not INVOICE_FILE.exists():
        raise FileNotFoundError(f"Clean invoice file not found: {INVOICE_FILE}")

    if not BANK_FILE.exists():
        raise FileNotFoundError(f"Clean bank file not found: {BANK_FILE}")

    invoices = pd.read_csv(INVOICE_FILE)
    bank = pd.read_csv(BANK_FILE)

    required_invoice_columns = [
        "invoice_id",
        "total_amount",
        "currency",
        "invoice_status",
        "vendor_name",
        "invoice_date",
    ]

    required_bank_columns = [
        "transaction_id",
        "transaction_date",
        "direction",
        "amount",
        "currency",
        "counterparty_name",
        "reference",
    ]

    missing_invoice = sorted(set(required_invoice_columns) - set(invoices.columns))
    missing_bank = sorted(set(required_bank_columns) - set(bank.columns))

    if missing_invoice:
        raise ValueError(f"Missing invoice columns: {missing_invoice}")

    if missing_bank:
        raise ValueError(f"Missing bank columns: {missing_bank}")

    invoices = invoices.copy()
    bank = bank.copy()

    if invoices["invoice_id"].isna().any():
        raise ValueError("Invoice data contains blank invoice_id values")

    invoices["invoice_id"] = invoices["invoice_id"].map(normalise_reference)

    if invoices["invoice_id"].duplicated().any():
        duplicates = invoices.loc[
            invoices["invoice_id"].duplicated(False), "invoice_id"
        ].tolist()
        raise ValueError(f"Invoice IDs must be unique. Duplicates: {duplicates[:10]}")

    if bank["transaction_id"].isna().any():
        raise ValueError("Bank data contains blank transaction_id values")

    if bank["transaction_id"].duplicated().any():
        duplicates = bank.loc[
            bank["transaction_id"].duplicated(False), "transaction_id"
        ].astype(str).tolist()
        raise ValueError(
            "Bank transaction_id values must be unique. "
            f"Duplicates: {duplicates[:10]}"
        )

    invoices["total_amount"] = pd.to_numeric(
        invoices["total_amount"], errors="raise"
    ).round(2)

    bank["amount"] = pd.to_numeric(bank["amount"], errors="raise").abs().round(2)

    invoices["currency"] = (
        invoices["currency"].fillna("").astype(str).str.strip().str.upper()
    )
    bank["currency"] = (
        bank["currency"].fillna("").astype(str).str.strip().str.upper()
    )

    invoices["invoice_date"] = pd.to_datetime(
        invoices["invoice_date"], errors="coerce"
    )
    bank["transaction_date"] = pd.to_datetime(
        bank["transaction_date"], errors="coerce"
    )

    bank["direction"] = (
        bank["direction"].fillna("").astype(str).str.strip().str.upper()
    )

    logger.info(
        "Loaded %s invoices and %s bank transactions",
        len(invoices),
        len(bank),
    )

    return invoices, bank


# ==================================================
# 4. PREPARE BANK TRANSACTIONS
# ==================================================

def prepare_bank_transactions(bank):
    bank = bank.copy().reset_index(drop=True)

    # Supplier invoice settlements are outgoing DEBIT transactions.
    bank["is_invoice_payment"] = bank["direction"].eq("DEBIT")

    bank["normalised_reference"] = bank["reference"].map(normalise_reference)
    bank["base_reference"] = bank["reference"].map(base_invoice_reference)

    # Preserve the source transaction ID. Do not generate replacement IDs.
    bank["allocation_status"] = "UNALLOCATED"

    logger.info(
        "Prepared %s bank transactions; %s are debit transactions",
        len(bank),
        int(bank["is_invoice_payment"].sum()),
    )

    return bank


# ==================================================
# 5. DUPLICATE-PAYMENT INDICATORS
# ==================================================

def find_potential_duplicate_groups(matched_bank):
    """
    Identify repeated payment signatures within one invoice reference.

    This is an indicator, not proof of fraud or a confirmed duplicate.
    Two legitimate instalments can have the same amount, so the result
    is only promoted to POTENTIAL_DUPLICATE_PAYMENT when the aggregate
    payment exceeds the invoice amount.
    """
    if matched_bank.empty:
        return []

    work = matched_bank.copy()
    work["_counterparty_key"] = work["counterparty_name"].map(normalise_name)

    signature_columns = [
        "amount",
        "currency",
        "_counterparty_key",
    ]

    duplicate_mask = work.duplicated(
        subset=signature_columns, keep=False
    )

    duplicate_rows = work.loc[duplicate_mask]

    return duplicate_rows.index.tolist()


# ==================================================
# 6. RECONCILE INVOICES
# ==================================================

def reconcile_invoices(invoices, bank):
    logger.info(
        "Starting invoice reconciliation with split-payment and exception detection"
    )

    invoices = invoices.copy().reset_index(drop=True)
    invoices["match_reference"] = invoices["invoice_id"].map(base_invoice_reference)

    bank = prepare_bank_transactions(bank)

    # Index outgoing debit transactions by base invoice reference.
    bank_index = {}

    for bank_idx, row in bank.iterrows():
        reference = row["base_reference"]

        if row["is_invoice_payment"] and reference:
            bank_index.setdefault(reference, []).append(bank_idx)

    matched_bank_indices = set()
    results = []

    for _, invoice in invoices.iterrows():
        invoice_id = invoice["invoice_id"]
        reference = invoice["match_reference"]
        invoice_amount = round(float(invoice["total_amount"]), 2)
        invoice_currency = str(invoice["currency"]).strip().upper()
        invoice_vendor = str(invoice["vendor_name"]).strip()

        candidates = bank_index.get(reference, []) if reference else []

        # A transaction can only be allocated once.
        available = [
            idx for idx in candidates if idx not in matched_bank_indices
        ]

        currency_compatible = [
            idx
            for idx in available
            if str(bank.loc[idx, "currency"]).strip().upper()
            == invoice_currency
        ]

        currency_mismatch_indices = [
            idx for idx in available if idx not in currency_compatible
        ]

        selected_indices = currency_compatible

        bank_paid_amount = 0.0
        difference = round(-invoice_amount, 2)
        outstanding_balance = invoice_amount
        overpayment_amount = 0.0

        transaction_ids = ""
        transaction_dates = ""
        transaction_amounts = ""
        bank_currencies = ""
        counterparty_names = ""
        bank_accounts = ""
        payment_references = ""
        payment_methods = ""
        mismatched_currency_transaction_ids = ""

        first_payment_date = pd.NaT
        last_payment_date = pd.NaT
        days_to_first_payment = None
        days_to_last_payment = None
        days_outstanding_as_of_run = None

        vendor_match_status = "NOT_ASSESSED"
        potential_duplicate_flag = False
        split_payment_flag = False
        exception_flags = []

        if not reference:
            status = "NO_INVOICE_REFERENCE"

        elif not candidates:
            status = "UNMATCHED_INVOICE"

        elif not available:
            status = "AMBIGUOUS_BANK_ALLOCATION"

        elif not selected_indices:
            status = "CURRENCY_MISMATCH"
            mismatched_currency_transaction_ids = joined_unique(
                bank.loc[currency_mismatch_indices, "transaction_id"]
            )

        else:
            matched_bank = bank.loc[selected_indices].copy()

            # All amounts in this calculation are in the invoice currency.
            # Transactions in other currencies are never added to this total.
            bank_paid_amount = round(float(matched_bank["amount"].sum()), 2)
            difference = round(bank_paid_amount - invoice_amount, 2)

            outstanding_balance = round(
                max(invoice_amount - bank_paid_amount, 0.0), 2
            )
            overpayment_amount = round(
                max(bank_paid_amount - invoice_amount, 0.0), 2
            )

            transaction_ids = joined_unique(matched_bank["transaction_id"])
            transaction_dates = joined_unique(
                matched_bank["transaction_date"].dt.strftime("%Y-%m-%d")
            )
            transaction_amounts = joined_unique(
                matched_bank.apply(
                    lambda row: (
                        f'{row["transaction_id"]}: '
                        f'{row["amount"]:.2f} {row["currency"]}'
                    ),
                    axis=1,
                )
            )
            bank_currencies = joined_unique(matched_bank["currency"])
            counterparty_names = joined_unique(matched_bank["counterparty_name"])
            bank_accounts = (
                joined_unique(matched_bank["bank_account"])
                if "bank_account" in matched_bank.columns
                else ""
            )
            payment_references = joined_unique(matched_bank["reference"])
            payment_methods = (
                joined_unique(matched_bank["payment_method"])
                if "payment_method" in matched_bank.columns
                else ""
            )

            split_payment_flag = bool(
                matched_bank["normalised_reference"].str.contains(
                    r"-P\d+$", regex=True, na=False
                ).any()
            )

            # Vendor validation is recorded separately from reference matching.
            invoice_vendor_key = normalise_name(invoice_vendor)
            counterparty_keys = {
                normalise_name(value)
                for value in matched_bank["counterparty_name"].dropna()
                if normalise_name(value)
            }

            if not invoice_vendor_key or not counterparty_keys:
                vendor_match_status = "NOT_ASSESSED"
            elif counterparty_keys == {invoice_vendor_key}:
                vendor_match_status = "MATCHED"
            else:
                vendor_match_status = "MISMATCH"
                exception_flags.append("VENDOR_MISMATCH")

            # Payment date analysis.
            valid_payment_dates = matched_bank["transaction_date"].dropna().sort_values()

            if not valid_payment_dates.empty:
                first_payment_date = valid_payment_dates.iloc[0]
                last_payment_date = valid_payment_dates.iloc[-1]

                if pd.notna(invoice["invoice_date"]):
                    days_to_first_payment = int(
                        (first_payment_date - invoice["invoice_date"]).days
                    )
                    days_to_last_payment = int(
                        (last_payment_date - invoice["invoice_date"]).days
                    )

            if outstanding_balance > AMOUNT_TOLERANCE and pd.notna(
                invoice["invoice_date"]
            ):
                days_outstanding_as_of_run = int(
                    (ANALYSIS_DATE - invoice["invoice_date"]).days
                )

            # Detect repeated payment signatures.
            duplicate_indices = find_potential_duplicate_groups(matched_bank)
            potential_duplicate_flag = bool(
                duplicate_indices
                and bank_paid_amount > invoice_amount + AMOUNT_TOLERANCE
            )

            if potential_duplicate_flag:
                exception_flags.append("POTENTIAL_DUPLICATE_PAYMENT")

            if currency_mismatch_indices:
                exception_flags.append("ADDITIONAL_CURRENCY_MISMATCH_TRANSACTIONS")
                mismatched_currency_transaction_ids = joined_unique(
                    bank.loc[currency_mismatch_indices, "transaction_id"]
                )

            # Classify the invoice settlement.
            if potential_duplicate_flag:
                status = "POTENTIAL_DUPLICATE_PAYMENT"
            elif vendor_match_status == "MISMATCH":
                status = "VENDOR_MISMATCH"
            elif abs(difference) <= AMOUNT_TOLERANCE:
                if len(selected_indices) == 1:
                    status = "MATCHED"
                elif split_payment_flag:
                    status = "MATCHED_SPLIT_PAYMENT"
                else:
                    status = "MATCHED_MULTIPLE_TRANSACTIONS"
            elif bank_paid_amount < invoice_amount:
                status = "PARTIAL_PAYMENT"
            else:
                status = "OVERPAYMENT"

            # Allocate only currency-compatible debit transactions.
            matched_bank_indices.update(selected_indices)
            bank.loc[selected_indices, "allocation_status"] = status

        # If other-currency transactions exist for the same reference,
        # retain them as unmatched rather than adding unlike currencies.
        for idx in currency_mismatch_indices:
            bank.loc[idx, "allocation_status"] = "CURRENCY_MISMATCH"

        # Add useful aging fields for paid and unpaid balances.
        if outstanding_balance <= AMOUNT_TOLERANCE:
            days_outstanding_as_of_run = 0
        elif days_outstanding_as_of_run is None and pd.notna(invoice["invoice_date"]):
            days_outstanding_as_of_run = int(
                (ANALYSIS_DATE - invoice["invoice_date"]).days
            )

        results.append(
            {
                "invoice_id": invoice_id,
                "vendor_name": invoice_vendor,
                "customer_name": invoice_vendor,  # Legacy output alias
                "invoice_date": invoice["invoice_date"],
                "invoice_status": invoice["invoice_status"],
                "invoice_reference": reference,
                "payment_id": reference,  # Legacy output alias
                "invoice_amount": invoice_amount,
                "invoice_currency": invoice_currency,
                "bank_paid_amount": bank_paid_amount,
                "bank_currency": bank_currencies,
                "difference": difference,
                "outstanding_balance": outstanding_balance,
                "overpayment_amount": overpayment_amount,
                "matched_transaction_count": len(selected_indices),
                "bank_transaction_ids": transaction_ids,
                "bank_transaction_dates": transaction_dates,
                "bank_transaction_amounts": transaction_amounts,
                "bank_counterparty_names": counterparty_names,
                "bank_accounts": bank_accounts,
                "payment_references": payment_references,
                "payment_methods": payment_methods,
                "mismatched_currency_transaction_ids": (
                    mismatched_currency_transaction_ids
                ),
                "vendor_match_status": vendor_match_status,
                "split_payment_flag": split_payment_flag,
                "potential_duplicate_flag": potential_duplicate_flag,
                "exception_flags": " | ".join(exception_flags),
                "first_payment_date": first_payment_date,
                "last_payment_date": last_payment_date,
                "days_to_first_payment": days_to_first_payment,
                "days_to_last_payment": days_to_last_payment,
                "days_outstanding_as_of_run": days_outstanding_as_of_run,
                "analysis_date": ANALYSIS_DATE.date(),
                "reconciliation_status": status,
            }
        )

    result_df = pd.DataFrame(results)

    logger.info(
        "Invoice reconciliation completed: %s invoices",
        len(result_df),
    )

    return result_df, bank, matched_bank_indices


# ==================================================
# 7. IDENTIFY UNMATCHED BANK DEBITS
# ==================================================

def identify_unmatched_bank_credits(bank, matched_bank_indices):
    """
    Legacy function name retained for compatibility.
    Returns debit transactions not allocated to an invoice.
    """
    unmatched = bank.loc[
        bank["is_invoice_payment"]
        & ~bank.index.isin(matched_bank_indices)
    ].copy()

    def reason(row):
        if row["allocation_status"] == "CURRENCY_MISMATCH":
            return "Reference found but transaction currency differs from invoice currency"
        if not row["base_reference"]:
            return "Missing bank invoice reference"
        if row["normalised_reference"] != row["base_reference"]:
            return "Split-payment reference could not be allocated to an invoice"
        return "No invoice matched by reference"

    unmatched["exception_reason"] = unmatched.apply(reason, axis=1)

    return unmatched.drop(
        columns=[
            "is_invoice_payment",
            "normalised_reference",
            "base_reference",
            "allocation_status",
        ],
        errors="ignore",
    )


# ==================================================
# 8. IDENTIFY RECONCILIATION EXCEPTIONS
# ==================================================

def identify_exceptions(result_df):
    exception_statuses = {
        "UNMATCHED_INVOICE",
        "NO_INVOICE_REFERENCE",
        "PARTIAL_PAYMENT",
        "OVERPAYMENT",
        "POTENTIAL_DUPLICATE_PAYMENT",
        "CURRENCY_MISMATCH",
        "VENDOR_MISMATCH",
        "AMBIGUOUS_BANK_ALLOCATION",
    }

    exceptions = result_df.loc[
        result_df["reconciliation_status"].isin(exception_statuses)
        | result_df["exception_flags"].fillna("").ne("")
    ].copy()

    exceptions["exception_reason"] = exceptions.apply(
        lambda row: (
            row["exception_flags"]
            if row["exception_flags"]
            else row["reconciliation_status"]
        ),
        axis=1,
    )

    return exceptions


# ==================================================
# 9. SAVE OUTPUTS
# ==================================================

def save_reconciliation_outputs(result_df, unmatched_bank_df, exceptions_df):
    RECONCILIATION_DIR.mkdir(parents=True, exist_ok=True)

    result_df.to_csv(RESULT_FILE, index=False)
    unmatched_bank_df.to_csv(UNMATCHED_BANK_FILE, index=False)
    exceptions_df.to_csv(EXCEPTIONS_FILE, index=False)

    logger.info("Saved reconciliation outputs to %s", RECONCILIATION_DIR)


# ==================================================
# 10. RECONCILIATION SUMMARY
# ==================================================

def print_reconciliation_summary(result_df, unmatched_bank_df, exceptions_df):
    print("\n========== RECONCILIATION SUMMARY ==========")
    print(f"Analysis date: {ANALYSIS_DATE.date()}")
    print(f"Total invoices: {len(result_df):,}")

    summary_statuses = [
        "MATCHED",
        "MATCHED_SPLIT_PAYMENT",
        "MATCHED_MULTIPLE_TRANSACTIONS",
        "POTENTIAL_DUPLICATE_PAYMENT",
        "PARTIAL_PAYMENT",
        "OVERPAYMENT",
        "CURRENCY_MISMATCH",
        "VENDOR_MISMATCH",
        "UNMATCHED_INVOICE",
        "NO_INVOICE_REFERENCE",
        "AMBIGUOUS_BANK_ALLOCATION",
    ]

    for status in summary_statuses:
        count = int(result_df["reconciliation_status"].eq(status).sum())
        print(f"{status.replace('_', ' ').title()}: {count:,}")

    print(f"Unmatched bank debit transactions: {len(unmatched_bank_df):,}")
    print(f"Total invoice exceptions: {len(exceptions_df):,}")

    print("\nRECONCILIATION PREVIEW")

    preview_cols = [
        "invoice_id",
        "invoice_amount",
        "invoice_currency",
        "bank_paid_amount",
        "outstanding_balance",
        "overpayment_amount",
        "reconciliation_status",
    ]

    print(result_df[preview_cols].head(10).to_string(index=False))
    print("============================================\n")


# ==================================================
# 11. MAIN PIPELINE
# ==================================================

def run_reconciliation():
    logger.info("STARTING INVOICE-BANK RECONCILIATION")

    invoices, bank = load_clean_data()

    result_df, prepared_bank, matched_bank_indices = reconcile_invoices(
        invoices, bank
    )

    unmatched_bank_df = identify_unmatched_bank_credits(
        prepared_bank, matched_bank_indices
    )

    exceptions_df = identify_exceptions(result_df)

    save_reconciliation_outputs(
        result_df,
        unmatched_bank_df,
        exceptions_df,
    )

    print_reconciliation_summary(
        result_df,
        unmatched_bank_df,
        exceptions_df,
    )

    logger.info("INVOICE-BANK RECONCILIATION COMPLETED")

    return {
        "reconciliation_results": result_df,
        "unmatched_bank_credits": unmatched_bank_df,
        "reconciliation_exceptions": exceptions_df,
    }


# ==================================================
# 12. EXECUTION
# ==================================================

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
    )

    run_reconciliation()

