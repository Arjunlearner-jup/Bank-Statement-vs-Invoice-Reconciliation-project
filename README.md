# Bank Statement vs Invoice Reconciliation

This project prepares vendor invoice and bank transaction data, reconciles outgoing bank payments against invoices, loads the resulting datasets into MySQL, and generates a Power BI report scaffold.

## Processing flow

1. Read the source invoice and bank CSV files.
2. Clean and validate them. Valid records go to `data/processed/`; rejected records go to `data/quarantine/` with a reason.
3. Reconcile cleaned invoices to bank debits by invoice reference. The reconciliation also checks currency and vendor name, and identifies partial payments, overpayments, split payments, possible duplicates, and unmatched records.
4. Load the clean, quarantined, and reconciliation datasets into MySQL.
5. Generate or refresh the Power BI PBIP report from the MySQL schema.

The invoice matching/reporting inputs are vendor invoices and bank transactions. `data/customer_master.csv` is present but is not part of the current invoice reconciliation flow.

## Input and output files

### Source files

- `data/invoices.csv` - vendor invoice details, including invoice ID, vendor, dates, currency, amounts, and status.
- `data/bank_transactions.csv` - bank transactions, including transaction ID, direction, amount, currency, counterparty, and reference.

### Generated files

- `data/processed/clean_invoices.csv`
- `data/processed/clean_bank_transactions.csv`
- `data/quarantine/quarantined_invoices.csv`
- `data/quarantine/quarantined_bank_transactions.csv`
- `data/reconciliation/reconciliation_results.csv` - one result per cleaned invoice.
- `data/reconciliation/reconciliation_exceptions.csv` - invoice results requiring review.
- `data/reconciliation/unmatched_bank_credits.csv` - legacy filename; the file contains unallocated bank **debits**.
- `logs/etl_pipeline.log` - log from the `main.py` orchestrator.

The reconciliation results include match status, invoice and payment amounts, outstanding or overpaid balance, payment transaction details, vendor comparison, and payment timing fields. Keep amounts in separate currencies unless you convert them using an agreed exchange-rate source.

## Requirements

- Python 3.10 or later
- MySQL Server, with a user allowed to create the project database and tables
- Power BI Desktop to open and view the generated `.pbip` report

Install the Python packages listed in `requirements.txt`:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The requirements file contains `pandas`, `numpy`, `SQLAlchemy`, `PyMySQL`, `fpdf2`, and `openpyxl`.

## Configure MySQL

From PowerShell, set the connection values before running the loader. The loader defaults to `localhost:3306`, user `root`, and database `bank_invoice`. If `MYSQL_PASSWORD` is not set, it prompts for the password.

```powershell
$env:MYSQL_HOST = "localhost"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_PASSWORD = "your-mysql-password"
$env:MYSQL_DATABASE = "bank_invoice"
$env:MYSQL_BATCH_SIZE = "500"
```

Use your actual MySQL credentials. Avoid committing passwords or `.env` files to source control.

## Run sequence

Run commands from the project root.

### 1. Check source files

```powershell
python -m src.ingest
```

This checks that the source files and expected columns are present and prints previews. Cleaning reads the source CSVs directly.

### 2. Clean and quarantine records

```powershell
python -m src.clean
```

This writes the two processed CSVs and two quarantine CSVs listed above.

### 3. Reconcile invoices and bank payments

```powershell
python -m src.reconciliation
```

This writes the three reconciliation CSVs. It must run after cleaning because it reads the processed CSVs.

### 4. Load datasets into MySQL

```powershell
python -m src.database_loader
```

The loader expects the two processed files, two quarantine files, and three reconciliation files to exist. It creates the `bank_invoice` database if needed and loads vendors, invoices, bank transactions, ETL audit data, and the five additional reconciliation/quarantine tables. It refreshes the data tables from the CSVs on each run; the ETL audit history is retained.

### 5. Generate the Power BI report

```powershell
python src/scaffold_pbip.py
```

The scaffold connects to MySQL and generates the five-page report under `powerbi/`. Open `powerbi/bank_statement_invoice_reconciliation.pbip` in Power BI Desktop. Existing report and semantic model folders are backed up when the scaffold is rerun.

## Important note about `main.py`

`main.py` currently calls `database_loader.run_database_loader()`, but `src/database_loader.py` exposes `main()` and does not define `run_database_loader()`. As a result, `python main.py` will fail at the database-load stage. Until those entry points are aligned, use the manual sequence above.

## Main analytics

- Invoice exposure and status by vendor, currency, date, and cost center.
- Bank debits and credits by date, currency, payment method, and bank account.
- Invoice payment outcomes, outstanding amounts, overpayments, vendor mismatches, and payment timing.
- Quarantined records and unmatched invoices or bank debits for investigation.

