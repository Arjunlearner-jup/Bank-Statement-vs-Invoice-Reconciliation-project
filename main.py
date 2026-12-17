
"""
main.py
-------
Master ETL orchestrator for Bank Statement vs Invoice Reconciliation.

Execution order:
    1. Source ingestion
    2. Data cleaning and validation
    3. Invoice-bank reconciliation
    4. MySQL database loading

Run:
    python main.py
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "etl_pipeline.log"

LOGGER = logging.getLogger("etl_pipeline")


def configure_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    LOGGER.propagate = False

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    file_handler = logging.FileHandler(
        LOG_FILE, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    LOGGER.addHandler(console_handler)
    LOGGER.addHandler(file_handler)


def log_stage_result(stage_name: str, result: Any) -> None:
    if result is None:
        return

    if isinstance(result, dict):
        for key, value in result.items():
            if hasattr(value, "__len__") and not isinstance(
                value, (str, bytes, dict)
            ):
                try:
                    LOGGER.info(
                        "%s | %s rows: %s",
                        stage_name, key, len(value)
                    )
                except TypeError:
                    pass

        summary = result.get("summary")
        if isinstance(summary, dict):
            for key, value in summary.items():
                if isinstance(value, (str, int, float, bool)):
                    LOGGER.info(
                        "%s | %s: %s", stage_name, key, value
                    )

    elif hasattr(result, "summary"):
        summary = getattr(result, "summary")
        if isinstance(summary, dict):
            for key, value in summary.items():
                if isinstance(value, (str, int, float, bool)):
                    LOGGER.info(
                        "%s | %s: %s", stage_name, key, value
                    )


# ==========================================================
# STAGE 1 - INGESTION
# ==========================================================

def run_ingestion_stage() -> Any:
    from src import ingest

    runner = getattr(ingest, "extract_all_data", None)

    if not callable(runner):
        raise AttributeError(
            "src/ingest.py must expose extract_all_data()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 1/4 - SOURCE INGESTION")
    LOGGER.info("=" * 68)

    result = runner()
    log_stage_result("INGESTION", result)

    LOGGER.info("Source ingestion completed.")
    return result


# ==========================================================
# STAGE 2 - CLEANING
# ==========================================================

def run_cleaning_stage() -> Any:
    from src import clean

    runner = getattr(clean, "run_cleaning_pipeline", None)

    if not callable(runner):
        runner = getattr(clean, "run_cleaning", None)

    if not callable(runner):
        raise AttributeError(
            "src/clean.py must expose "
            "run_cleaning_pipeline() or run_cleaning()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 2/4 - DATA CLEANING AND VALIDATION")
    LOGGER.info("=" * 68)

    result = runner()
    log_stage_result("CLEANING", result)

    processed_dir = PROJECT_ROOT / "data" / "processed"

    expected_files = [
        processed_dir / "clean_invoices.csv",
        processed_dir / "clean_bank_transactions.csv",
    ]

    missing = [
        str(path) for path in expected_files
        if not path.is_file()
    ]

    if missing:
        raise FileNotFoundError(
            "Cleaning stage did not generate: "
            + ", ".join(missing)
        )

    LOGGER.info("Both cleaned datasets are present.")
    return result


# ==========================================================
# STAGE 3 - RECONCILIATION
# ==========================================================

def run_reconciliation_stage() -> Any:
    from src import reconciliation

    runner = getattr(reconciliation, "run_reconciliation", None)

    if not callable(runner):
        raise AttributeError(
            "src/reconciliation.py must expose "
            "run_reconciliation()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 3/4 - INVOICE-BANK RECONCILIATION")
    LOGGER.info("=" * 68)

    result = runner()

    log_stage_result("RECONCILIATION", result)

    reconciliation_dir = (
        PROJECT_ROOT / "data" / "reconciliation"
    )

    expected_files = [
        reconciliation_dir / "reconciliation_results.csv",
        reconciliation_dir / "unmatched_bank_credits.csv",
        reconciliation_dir / "reconciliation_exceptions.csv",
    ]

    missing = [
        str(path) for path in expected_files
        if not path.is_file()
    ]

    if missing:
        raise FileNotFoundError(
            "Reconciliation stage did not generate: "
            + ", ".join(missing)
        )

    LOGGER.info(
        "All three reconciliation output files are present."
    )

    LOGGER.info("Invoice-bank reconciliation completed.")
    return result


# ==========================================================
# STAGE 4 - MYSQL DATABASE LOAD
# ==========================================================

def run_database_stage() -> Any:
    from src import database_loader

    runner = getattr(
        database_loader, "run_database_loader", None
    )

    if not callable(runner):
        raise AttributeError(
            "src/database_loader.py must expose "
            "run_database_loader()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 4/4 - MYSQL DATABASE LOAD")
    LOGGER.info("=" * 68)

    result = runner()

    log_stage_result("DATABASE LOAD", result)

    LOGGER.info("MySQL database load completed.")
    return result



# ==========================================================
# STAGE 5 - POWER BI PBIP GENERATION
# ==========================================================

def run_powerbi_stage() -> Any:
    from src import scaffold_pbip

    runner = getattr(scaffold_pbip, "run_scaffold_pbip", None)

    if not callable(runner):
        raise AttributeError(
            "src/scaffold_pbip.py must expose run_scaffold_pbip()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 5/5 - POWER BI PBIP GENERATION")
    LOGGER.info("=" * 68)

    result = runner()

    log_stage_result("POWER BI PBIP GENERATION", result)

    if isinstance(result, dict):
        pbip_file = result.get("pbip_file")
        if pbip_file is not None and not Path(pbip_file).is_file():
            raise FileNotFoundError(
                f"PBIP generator reported a file that does not exist: {pbip_file}"
            )

    LOGGER.info("Power BI PBIP generation completed.")
    return result


# ==========================================================
# MASTER ETL ORCHESTRATOR
# ==========================================================

def run_etl_pipeline() -> int:

    configure_logging()
    pipeline_started = time.perf_counter()

    LOGGER.info("#" * 68)
    LOGGER.info(
        "BANK STATEMENT VS INVOICE RECONCILIATION - ETL PIPELINE"
    )
    LOGGER.info("Project root: %s", PROJECT_ROOT)
    LOGGER.info("#" * 68)

    stages = [
        ("INGESTION", run_ingestion_stage),
        ("CLEANING", run_cleaning_stage),
        ("RECONCILIATION", run_reconciliation_stage),
        ("DATABASE LOAD", run_database_stage),
        ("POWER BI PBIP GENERATION", run_powerbi_stage),
    ]

    completed = []

    try:
        for stage_name, stage_function in stages:

            stage_started = time.perf_counter()

            LOGGER.info("Starting %s stage.", stage_name)

            stage_function()

            elapsed = time.perf_counter() - stage_started

            completed.append(stage_name)

            LOGGER.info(
                "%s stage completed in %.2f seconds.",
                stage_name,
                elapsed,
            )

        total_elapsed = (
            time.perf_counter() - pipeline_started
        )

        LOGGER.info("#" * 68)
        LOGGER.info("ETL PIPELINE COMPLETED SUCCESSFULLY")
        LOGGER.info(
            "Completed stages: %s",
            " -> ".join(completed)
        )
        LOGGER.info(
            "Total duration: %.2f seconds",
            total_elapsed
        )
        LOGGER.info("Pipeline log: %s", LOG_FILE)
        LOGGER.info("#" * 68)

        print("\n========== ETL PIPELINE SUMMARY ==========")
        print("Status: SUCCESS")
        print(
            "Stages: Ingestion -> Cleaning -> Reconciliation -> "
            "MySQL Load -> Power BI PBIP Generation"
        )
        print(f"Duration: {total_elapsed:.2f} seconds")
        print(f"Log file: {LOG_FILE}")
        print("==========================================")

        return 0

    except Exception:

        LOGGER.exception(
            "ETL PIPELINE FAILED. Later stages were not executed."
        )

        print(
            "\nETL pipeline failed. Check the error above "
            "and the log file:"
        )
        print(LOG_FILE)

        return 1


if __name__ == "__main__":
    raise SystemExit(run_etl_pipeline())
