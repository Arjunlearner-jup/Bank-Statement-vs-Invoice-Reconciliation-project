"""
main.py
-------
Master ETL orchestrator for the Bank Statement vs Invoice Reconciliation
project.

Execution order:
    1. Ingest source files
    2. Clean and validate invoices and bank transactions
    3. Load clean records into MySQL

Run from the project root:
    python main.py
or:
    python -m main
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
    """Configure console and file logging once for the master pipeline."""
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
        LOG_FILE,
        encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    LOGGER.addHandler(console_handler)
    LOGGER.addHandler(file_handler)


def log_stage_result(stage_name: str, result: Any) -> None:
    """Log useful counts from a module result without assuming its exact type."""
    if result is None:
        return

    if isinstance(result, dict):
        for key, value in result.items():
            if hasattr(value, "__len__") and not isinstance(
                value, (str, bytes, dict)
            ):
                try:
                    LOGGER.info("%s | %s rows: %s", stage_name, key, len(value))
                except TypeError:
                    pass

        summary = result.get("summary")
        if isinstance(summary, dict):
            for key, value in summary.items():
                if isinstance(value, (str, int, float, bool)):
                    LOGGER.info("%s | %s: %s", stage_name, key, value)

    elif hasattr(result, "summary"):
        summary = getattr(result, "summary")
        if isinstance(summary, dict):
            for key, value in summary.items():
                if isinstance(value, (str, int, float, bool)):
                    LOGGER.info("%s | %s: %s", stage_name, key, value)


def run_ingestion_stage() -> Any:
    """Run source extraction using the public entry point in src/ingest.py."""
    from src import ingest

    # This project exposes extract_all_data() as its ingestion entry point.
    runner = getattr(ingest, "extract_all_data", None)

    if not callable(runner):
        raise AttributeError(
            "src/ingest.py must expose extract_all_data()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 1/3 - SOURCE INGESTION")
    LOGGER.info("=" * 68)

    result = runner()
    log_stage_result("INGESTION", result)

    LOGGER.info("Source ingestion completed.")
    return result


def run_cleaning_stage() -> Any:
    """Run invoice and bank transaction cleaning using src/clean.py."""
    from src import clean

    runner = getattr(clean, "run_cleaning_pipeline", None)
    if not callable(runner):
        runner = getattr(clean, "run_cleaning", None)

    if not callable(runner):
        raise AttributeError(
            "src/clean.py must expose run_cleaning_pipeline() "
            "or run_cleaning()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 2/3 - DATA CLEANING AND VALIDATION")
    LOGGER.info("=" * 68)

    result = runner()
    log_stage_result("CLEANING", result)

    # Confirm that the two output files expected by database_loader exist.
    processed_dir = PROJECT_ROOT / "data" / "processed"
    expected_files = (
        processed_dir / "clean_invoices.csv",
        processed_dir / "clean_bank_transactions.csv",
    )

    missing_files = [str(path) for path in expected_files if not path.is_file()]
    if missing_files:
        raise FileNotFoundError(
            "Cleaning stage did not create the CSV file(s) required by "
            "database_loader.py: " + ", ".join(missing_files)
        )

    LOGGER.info("Both cleaned datasets are present.")
    return result


def run_database_stage() -> Any:
    """Create/verify MySQL tables and load the cleaned datasets."""
    from src import database_loader

    runner = getattr(database_loader, "run_database_loader", None)
    if not callable(runner):
        raise AttributeError(
            "src/database_loader.py must expose run_database_loader()."
        )

    LOGGER.info("=" * 68)
    LOGGER.info("STAGE 3/3 - MYSQL DATABASE LOAD")
    LOGGER.info("=" * 68)

    result = runner()
    LOGGER.info("MySQL database load completed.")
    return result


def run_etl_pipeline() -> int:
    """Run all ETL stages in order; stop immediately if a stage fails."""
    configure_logging()
    pipeline_started = time.perf_counter()

    LOGGER.info("#" * 68)
    LOGGER.info("BANK STATEMENT VS INVOICE RECONCILIATION - ETL PIPELINE")
    LOGGER.info("Project root: %s", PROJECT_ROOT)
    LOGGER.info("#" * 68)

    stages = [
        ("INGESTION", run_ingestion_stage),
        ("CLEANING", run_cleaning_stage),
        ("DATABASE LOAD", run_database_stage),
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

        total_elapsed = time.perf_counter() - pipeline_started

        LOGGER.info("#" * 68)
        LOGGER.info("ETL PIPELINE COMPLETED SUCCESSFULLY")
        LOGGER.info("Completed stages: %s", " -> ".join(completed))
        LOGGER.info("Total duration: %.2f seconds", total_elapsed)
        LOGGER.info("Pipeline log: %s", LOG_FILE)
        LOGGER.info("#" * 68)

        print("\n========== ETL PIPELINE SUMMARY ==========")
        print("Status: SUCCESS")
        print("Stages: Ingestion -> Cleaning -> MySQL Load")
        print(f"Duration: {total_elapsed:.2f} seconds")
        print(f"Log file: {LOG_FILE}")
        print("==========================================")

        return 0

    except Exception:
        LOGGER.exception(
            "ETL PIPELINE FAILED. Later stages were not executed."
        )
        print(
            "\nETL pipeline failed. Check the error above and the log file:"
        )
        print(LOG_FILE)
        return 1


if __name__ == "__main__":
    raise SystemExit(run_etl_pipeline())
