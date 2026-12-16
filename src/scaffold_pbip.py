from __future__ import annotations

"""
Generate a five-page Power BI PBIP report for Bank Statement vs Invoice
Reconciliation. The semantic model is generated from the live MySQL schema.

Run from the project root:
    python src/scaffold_pbip.py

Environment:
    MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DATABASE

The generator imports MySQL tables only. It does not read CSV files.
Existing report/model folders are backed up before replacement.
"""

import argparse
import getpass
import json
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PAGE_WIDTH = 1280
PAGE_HEIGHT = 720
REPORT_VERSION = "5.55"
THEME_NAME = "CY24SU06"

PAGES = [
    "Financial Overview",
    "Bank Transactions Analysis",
    "Invoice-to-Bank Reconciliation",
    "Data Quality & Quarantine",
    "Unmatched Transactions & Investigation",
]

REQUIRED_TABLES = {
    "vendors", "invoices", "bank_transactions", "etl_load_audit",
    "reconciliation_results", "reconciliation_exceptions",
    "unmatched_bank_debits", "quarantine_invoices",
    "quarantine_bank_transactions",
}

# Column names are inspected at runtime. These aliases allow the generator to
# adapt to reasonable naming variations without inventing fields.
CANDIDATES = {
    "invoice_id": ["invoice_id"],
    "transaction_id": ["transaction_id", "bank_transaction_id"],
    "vendor_id": ["vendor_id"],
    "vendor_name": ["vendor_name", "counterparty_name"],
    "invoice_date": ["invoice_date"],
    "due_date": ["due_date"],
    "transaction_date": ["transaction_date", "bank_date", "payment_date"],
    "currency": ["currency"],
    "invoice_amount": ["invoice_amount", "total_amount", "invoice_total"],
    "paid_amount": ["bank_paid_amount", "paid_amount", "matched_amount", "total_paid"],
    "outstanding": ["outstanding_amount", "outstanding_balance", "remaining_amount"],
    "overpayment": ["overpayment_amount", "overpayment"],
    "status": ["reconciliation_status", "match_status", "status"],
    "invoice_status": ["invoice_status"],
    "direction": ["direction"],
    "debit_amount": ["debit_amount"],
    "credit_amount": ["credit_amount"],
    "amount": ["amount"],
    "bank_account": ["bank_account"],
    "counterparty": ["counterparty_name", "vendor_name"],
    "payment_method": ["payment_method"],
    "reason": ["exception_reason", "quarantine_reason", "reason", "issue_reason"],
    "description": ["description"],
}

def lineage() -> str:
    return str(uuid.uuid4())

def write_utf8(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.lstrip("\ufeff"), encoding="utf-8", newline="\n")

def write_json(path: Path, payload: Any) -> None:
    write_utf8(path, json.dumps(payload, indent=2, ensure_ascii=False))

def map_sql_type(sql_type: Any, column_name: str) -> str:
    name = type(sql_type).__name__.lower()
    if "bool" in name or column_name.startswith("is_"):
        return "boolean"
    if any(x in name for x in ("datetime", "timestamp", "date")):
        return "dateTime"
    if any(x in name for x in ("int", "bigint", "smallint", "tinyint")):
        return "int64"
    if any(x in name for x in ("float", "double", "decimal", "numeric", "real")):
        return "double"
    return "string"

def connect_and_inspect(host: str, port: int, user: str, password: str, database: str):
    url = URL.create(
        "mysql+pymysql", username=user, password=password, host=host,
        port=port, database=database, query={"charset": "utf8mb4"},
    )
    engine = create_engine(url, pool_pre_ping=True, pool_recycle=3600)
    inspector = inspect(engine)
    available = set(inspector.get_table_names())
    missing = REQUIRED_TABLES - available
    if missing:
        engine.dispose()
        raise RuntimeError(
            f"Database '{database}' is missing expected tables: {sorted(missing)}. "
            f"Tables found: {sorted(available)}"
        )
    schemas: dict[str, list[tuple[str, str]]] = {}
    for table in sorted(REQUIRED_TABLES):
        schemas[table] = [
            (col["name"], map_sql_type(col["type"], col["name"]))
            for col in inspector.get_columns(table)
        ]
        if not schemas[table]:
            engine.dispose()
            raise RuntimeError(f"Table '{table}' has no columns.")
    return engine, schemas, available

def colnames(schemas: dict[str, list[tuple[str, str]]], table: str) -> set[str]:
    return {name for name, _ in schemas.get(table, [])}

def pick(schemas: dict[str, list[tuple[str, str]]], table: str, key: str) -> str | None:
    available = colnames(schemas, table)
    return next((candidate for candidate in CANDIDATES.get(key, []) if candidate in available), None)

def tmdl_model(tables: list[str]) -> str:
    refs = "\n".join(f"ref table {table}" for table in [*tables, "_Measures"])
    return (
        "model Model\n"
        "\tculture: en-IE\n"
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3\n"
        "\tsourceQueryCulture: en-IE\n"
        "\tdataAccessOptions\n"
        "\t\tlegacyRedirects\n"
        "\t\treturnErrorValuesAsNull\n\n"
        f"{refs}\n"
    )

def build_table_tmdl(table: str, columns: list[tuple[str, str]],
                     mysql_server: str, database: str) -> str:
    key_map = {
        "vendors": "vendor_id", "invoices": "invoice_id",
        "bank_transactions": "transaction_id", "etl_load_audit": "load_id",
    }
    blocks = []
    for col, dtype in columns:
        key_line = "\n\t\tisKey" if col == key_map.get(table) else ""
        blocks.append(
            f"\tcolumn '{col}'\n\t\tdataType: {dtype}{key_line}\n"
            f"\t\tlineageTag: {lineage()}\n\t\tsummarizeBy: none\n"
            f"\t\tsourceColumn: {col}"
        )
    return (
        f"table '{table}'\n\tlineageTag: {lineage()}\n\n"
        + "\n\n".join(blocks)
        + "\n\n"
        f"\tpartition '{table}' = m\n\t\tmode: import\n\t\tsource =\n"
        "\t\t\tlet\n"
        f'                Source = MySQL.Database("{mysql_server}", "{database}"),\n'
        f'                SourceTable = Source{{[Schema="{database}",Item="{table}"]}}[Data]\n'
        "\t\t\tin\n\t\t\t\tSourceTable\n"
    )

def measure_definitions(schemas: dict[str, list[tuple[str, str]]]):
    measures: list[tuple[str, str, str]] = []
    def add(name: str, expr: str, fmt: str = "#,##0"):
        measures.append((name, expr, fmt))

    add("Invoice Count", "COUNTROWS(invoices)")
    add("Invoice Value", "SUM(invoices[total_amount])", "#,##0.00")
    add("Vendor Count", "DISTINCTCOUNT(invoices[vendor_id])")
    add("Open Invoice Count",
        'CALCULATE(COUNTROWS(invoices), FILTER(invoices, NOT (invoices[invoice_status] IN {"PAID","CLOSED","CANCELLED"})))')
    add("Overdue Invoice Count",
        'CALCULATE(COUNTROWS(invoices), FILTER(invoices, invoices[due_date] < TODAY() && NOT (invoices[invoice_status] IN {"PAID","CLOSED","CANCELLED"})))')
    add("Bank Transaction Count", "COUNTROWS(bank_transactions)")
    add("Debit Transaction Count",
        'CALCULATE(COUNTROWS(bank_transactions), bank_transactions[direction] = "DEBIT")')
    add("Credit Transaction Count",
        'CALCULATE(COUNTROWS(bank_transactions), bank_transactions[direction] = "CREDIT")')
    add("Debit Amount", "SUM(bank_transactions[debit_amount])", "#,##0.00")
    add("Credit Amount", "SUM(bank_transactions[credit_amount])", "#,##0.00")

    rec_status = pick(schemas, "reconciliation_results", "status")
    if rec_status:
        add("Reconciliation Invoice Count", "COUNTROWS(reconciliation_results)")
        add("Matched Invoice Count",
            f'CALCULATE(COUNTROWS(reconciliation_results), FILTER(reconciliation_results, CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "MATCHED") && NOT CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "UNMATCHED") && NOT CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "POTENTIAL_DUPLICATE")))')
        add("Unmatched Invoice Count",
            f'CALCULATE(COUNTROWS(reconciliation_results), FILTER(reconciliation_results, CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "UNMATCHED")))')
        add("Potential Duplicate Count",
            f'CALCULATE(COUNTROWS(reconciliation_results), FILTER(reconciliation_results, CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "DUPLICATE")))')
        add("Partial Payment Count",
            f'CALCULATE(COUNTROWS(reconciliation_results), FILTER(reconciliation_results, CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "PARTIAL")))')
        add("Overpayment Count",
            f'CALCULATE(COUNTROWS(reconciliation_results), FILTER(reconciliation_results, CONTAINSSTRING(UPPER(reconciliation_results[{rec_status}]), "OVERPAYMENT")))')
    add("Reconciliation Exception Count", "COUNTROWS(reconciliation_exceptions)")
    add("Unmatched Bank Debit Count", "COUNTROWS(unmatched_bank_debits)")
    add("Quarantined Invoice Count", "COUNTROWS(quarantine_invoices)")
    add("Quarantined Bank Transaction Count", "COUNTROWS(quarantine_bank_transactions)")
    add("Quarantined Record Count",
        "COUNTROWS(quarantine_invoices) + COUNTROWS(quarantine_bank_transactions)")

    # Amount measures are added only when a plausible numeric field exists.
    rec_invoice_amount = pick(schemas, "reconciliation_results", "invoice_amount")
    rec_paid_amount = pick(schemas, "reconciliation_results", "paid_amount")
    rec_outstanding = pick(schemas, "reconciliation_results", "outstanding")
    rec_overpayment = pick(schemas, "reconciliation_results", "overpayment")
    if rec_invoice_amount:
        add("Reconciliation Invoice Amount",
            f"SUM(reconciliation_results[{rec_invoice_amount}])", "#,##0.00")
    if rec_paid_amount:
        add("Reconciled Bank Paid Amount",
            f"SUM(reconciliation_results[{rec_paid_amount}])", "#,##0.00")
    if rec_outstanding:
        add("Outstanding Amount",
            f"SUM(reconciliation_results[{rec_outstanding}])", "#,##0.00")
    if rec_overpayment:
        add("Overpayment Amount",
            f"SUM(reconciliation_results[{rec_overpayment}])", "#,##0.00")

    return measures

def tmdl_measures(measures: list[tuple[str, str, str]]) -> str:
    body = "\n\n".join(
        f"\tmeasure '{name}' = {expr}\n"
        f"\t\tformatString: {fmt}\n"
        f"\t\tlineageTag: {lineage()}"
        for name, expr, fmt in measures
    )
    return (
        "table '_Measures'\n"
        f"\tlineageTag: {lineage()}\n\n{body}\n\n"
        "\tcolumn HiddenCol\n\t\tdataType: int64\n\t\tisHidden\n"
        f"\t\tlineageTag: {lineage()}\n\t\tsummarizeBy: none\n"
        "\t\tsourceColumn: [Value]\n\n"
        "\tpartition '_Measures' = calculated\n\t\tmode: import\n\t\tsource = {0}\n"
    )

def tmdl_relationships(schemas: dict[str, list[tuple[str, str]]]) -> str:
    relationships = []
    def relation(from_table: str, from_col: str, to_table: str, to_col: str):
        if from_col in colnames(schemas, from_table) and to_col in colnames(schemas, to_table):
            relationships.append(
                f"relationship {lineage()}\n"
                f"\tfromColumn: '{from_table}'.'{from_col}'\n"
                f"\ttoColumn: '{to_table}'.'{to_col}'"
            )
    relation("invoices", "vendor_id", "vendors", "vendor_id")
    relation("reconciliation_results", "invoice_id", "invoices", "invoice_id")
    relation("reconciliation_exceptions", "invoice_id", "invoices", "invoice_id")
    return "\n\n".join(relationships) + ("\n" if relationships else "")

def column_select(alias: str, table: str, column: str) -> dict[str, Any]:
    return {"Column": {"Expression": {"SourceRef": {"Source": alias}},
                       "Property": column}, "Name": f"{table}.{column}"}

def measure_select(name: str) -> dict[str, Any]:
    return {"Measure": {"Expression": {"SourceRef": {"Source": "m"}},
                        "Property": name}, "Name": f"_Measures.{name}"}

def visual(vid: str, kind: str, x: int, y: int, w: int, h: int, order: int,
           projections: dict[str, Any], selects: list[dict[str, Any]],
           tables: list[tuple[str, str]]) -> dict[str, Any]:
    query = {"Version": 2,
             "From": [{"Name": alias, "Entity": table, "Type": 0} for alias, table in tables],
             "Select": selects}
    cfg = {
        "name": vid,
        "layouts": [{"id": 0, "position": {"x": x, "y": y, "z": order * 1000,
                                             "width": w, "height": h, "tabOrder": order}}],
        "singleVisual": {"visualType": kind, "projections": projections,
                         "prototypeQuery": query, "drillFilterOtherVisuals": True},
    }
    return {"x": x, "y": y, "z": order * 1000, "width": w, "height": h,
            "tabOrder": order, "config": json.dumps(cfg, separators=(",", ":")),
            "filters": "[]"}

def header(title: str, subtitle: str) -> dict[str, Any]:
    cfg = {
        "name": "vis_page_header",
        "layouts": [{"id": 0, "position": {"x": 20, "y": 12, "z": 1000,
                                             "width": 1240, "height": 48, "tabOrder": 1}}],
        "singleVisual": {"visualType": "textbox", "drillFilterOtherVisuals": True,
                         "objects": {"general": [{"properties": {"paragraphs": [
                             {"textRuns": [{"value": title, "textStyle": {
                                 "fontWeight": "bold", "fontSize": "20pt", "color": "#1B365D"}}]},
                             {"textRuns": [{"value": subtitle, "textStyle": {
                                 "fontSize": "9pt", "color": "#666666"}}]},
                         ]}}]}},
    }
    return {"x": 20, "y": 12, "z": 1000, "width": 1240, "height": 48,
            "tabOrder": 1, "config": json.dumps(cfg, separators=(",", ":")), "filters": "[]"}

def card(name: str, vid: str, x: int, y: int, order: int) -> dict[str, Any]:
    return visual(vid, "card", x, y, 280, 100, order,
                  {"Values": [{"queryRef": f"_Measures.{name}", "active": True}]},
                  [measure_select(name)], [("m", "_Measures")])

def chart(vid: str, kind: str, table: str, category: str, measure: str,
          x: int, y: int, w: int, h: int, order: int) -> dict[str, Any]:
    return visual(vid, kind, x, y, w, h, order,
                  {"Category": [{"queryRef": f"{table}.{category}", "active": True}],
                   "Y": [{"queryRef": f"_Measures.{measure}", "active": True}]},
                  [column_select("c", table, category), measure_select(measure)],
                  [("c", table), ("m", "_Measures")])

def table_visual(vid: str, x: int, y: int, w: int, h: int, order: int,
                 columns: list[tuple[str, str]]) -> dict[str, Any]:
    aliases, sources, selects, refs = {}, [], [], []
    for table, column in columns:
        if column not in colnames(CURRENT_SCHEMAS, table):
            continue
        alias = aliases.get(table)
        if alias is None:
            alias = f"t{len(aliases) + 1}"
            aliases[table] = alias
            sources.append((alias, table))
        selects.append(column_select(alias, table, column))
        refs.append({"queryRef": f"{table}.{column}"})
    if not refs:
        return {}
    return visual(vid, "tableEx", x, y, w, h, order, {"Values": refs}, selects, sources)

def slicer(table: str, column: str, vid: str, x: int, order: int) -> dict[str, Any]:
    if column not in colnames(CURRENT_SCHEMAS, table):
        return {}
    return visual(vid, "slicer", x, 68, 250, 62, order,
                  {"Values": [{"queryRef": f"{table}.{column}", "active": True}]},
                  [column_select("s", table, column)], [("s", table)])

def keep(items):
    return [item for item in items if item]

CURRENT_SCHEMAS: dict[str, list[tuple[str, str]]] = {}

def build_pages(schemas, measures):
    global CURRENT_SCHEMAS
    CURRENT_SCHEMAS = schemas
    measure_names = {m[0] for m in measures}
    pages = []

    # Page 1: invoice financial overview.
    v = [header(PAGES[0], "Invoice exposure, supplier concentration and status. Select a currency before interpreting monetary values."),
         slicer("invoices", "currency", "slicer_invoice_currency", 20, 2),
         slicer("invoices", "invoice_status", "slicer_invoice_status", 285, 3),
         slicer("invoices", "cost_center", "slicer_cost_center", 550, 4)]
    for i, name in enumerate(["Invoice Count", "Invoice Value", "Vendor Count", "Open Invoice Count"]):
        if name in measure_names:
            v.append(card(name, f"p1_card_{i}", 20 + i * 310, 150, 5 + i))
    if "Invoice Value" in measure_names:
        v.append(chart("p1_invoice_month", "clusteredColumnChart", "invoices", "invoice_date",
                       "Invoice Value", 20, 285, 600, 350, 10))
        v.append(chart("p1_vendor_value", "clusteredBarChart", "vendors", "vendor_name",
                       "Invoice Value", 640, 285, 620, 350, 11))
    pages.append(keep(v))

    # Page 2: bank cash movement.
    v = [header(PAGES[1], "Bank inflows and outflows by currency, date, payment method and account."),
         slicer("bank_transactions", "currency", "slicer_bank_currency", 20, 2),
         slicer("bank_transactions", "direction", "slicer_bank_direction", 285, 3),
         slicer("bank_transactions", "payment_method", "slicer_payment_method", 550, 4)]
    for i, name in enumerate(["Bank Transaction Count", "Debit Transaction Count",
                              "Credit Transaction Count", "Debit Amount"]):
        if name in measure_names:
            v.append(card(name, f"p2_card_{i}", 20 + i * 310, 150, 5 + i))
    if "Debit Amount" in measure_names:
        v.append(chart("p2_debits_account", "clusteredBarChart", "bank_transactions",
                       "bank_account", "Debit Amount", 20, 285, 600, 350, 10))
    if "Credit Amount" in measure_names:
        v.append(chart("p2_credits_counterparty", "clusteredBarChart", "bank_transactions",
                       "counterparty_name", "Credit Amount", 640, 285, 620, 350, 11))
    pages.append(keep(v))

    # Page 3: reconciliation outcomes. All visuals are sourced from the
    # reconciliation fact, not inferred by comparing separate invoice/bank totals.
    v = [header(PAGES[2], "Actual reconciliation outcomes, payment allocations and invoice-level exceptions."),
         slicer("reconciliation_results", "currency", "slicer_recon_currency", 20, 2)]
    status_col = pick(schemas, "reconciliation_results", "status")
    if status_col:
        v.append(slicer("reconciliation_results", status_col, "slicer_recon_status", 285, 3))
    cards = ["Reconciliation Invoice Count", "Matched Invoice Count", "Unmatched Invoice Count",
             "Potential Duplicate Count", "Partial Payment Count", "Overpayment Count"]
    x_positions = [20, 330, 640, 950]
    for i, name in enumerate(cards[:4]):
        if name in measure_names:
            v.append(card(name, f"p3_card_{i}", x_positions[i], 150, 4 + i))
    if status_col:
        v.append(chart("p3_status_distribution", "donutChart", "reconciliation_results",
                       status_col, "Reconciliation Invoice Count", 20, 285, 560, 330, 10))
    detail_cols = []
    for logical in ["invoice_id", "vendor_name", "invoice_amount", "currency", "paid_amount",
                    "outstanding", "overpayment", "status"]:
        col = pick(schemas, "reconciliation_results", logical)
        if col:
            detail_cols.append(("reconciliation_results", col))
    if detail_cols:
        v.append(table_visual("p3_invoice_reconciliation_detail", 600, 285, 660, 330, 11, detail_cols))
    pages.append(keep(v))

    # Page 4: quarantined data and exception analysis.
    v = [header(PAGES[3], "Quarantined source records and reconciliation exceptions. These records are excluded from clean operational facts."),
         card("Quarantined Invoice Count", "p4_quarantine_invoices", 20, 150, 2),
         card("Quarantined Bank Transaction Count", "p4_quarantine_bank", 330, 150, 3),
         card("Reconciliation Exception Count", "p4_exception_count", 640, 150, 4),
         card("Quarantined Record Count", "p4_quarantine_total", 950, 150, 5)]
    reason = pick(schemas, "reconciliation_exceptions", "reason")
    if reason:
        v.append(chart("p4_exception_reason", "clusteredBarChart", "reconciliation_exceptions",
                       reason, "Reconciliation Exception Count", 20, 285, 600, 330, 6))
    q_reason = pick(schemas, "quarantine_invoices", "reason")
    if q_reason:
        v.append(chart("p4_invoice_quarantine_reason", "clusteredBarChart", "quarantine_invoices",
                       q_reason, "Quarantined Invoice Count", 640, 285, 620, 330, 7))
    pages.append(keep(v))

    # Page 5: unmatched debit and invoice investigation.
    v = [header(PAGES[4], "Investigate unmatched invoices and unmatched bank debit transactions separately."),
         card("Unmatched Invoice Count", "p5_unmatched_invoices", 20, 150, 2),
         card("Unmatched Bank Debit Count", "p5_unmatched_debits", 330, 150, 3)]
    inv_cols = []
    for col in ["invoice_id", "vendor_id", "invoice_date", "due_date", "currency", "total_amount", "invoice_status"]:
        if col in colnames(schemas, "reconciliation_results"):
            inv_cols.append(("reconciliation_results", col))
        elif col in colnames(schemas, "invoices"):
            inv_cols.append(("invoices", col))
    debit_cols = []
    for logical in ["transaction_id", "transaction_date", "amount", "currency", "counterparty",
                    "bank_account", "reason", "description"]:
        col = pick(schemas, "unmatched_bank_debits", logical)
        if col:
            debit_cols.append(("unmatched_bank_debits", col))
    if inv_cols:
        v.append(table_visual("p5_unmatched_invoice_detail", 20, 285, 610, 350, 4, inv_cols))
    if debit_cols:
        v.append(table_visual("p5_unmatched_debit_detail", 650, 285, 610, 350, 5, debit_cols))
    pages.append(keep(v))
    return pages

def section(index: int, display_name: str, visuals: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": index, "name": f"ReportSection{index + 1}",
            "displayName": display_name, "filters": "[]", "ordinal": index,
            "visualContainers": visuals, "config": "{}", "displayOption": 1,
            "width": PAGE_WIDTH, "height": PAGE_HEIGHT}

def backup_existing(path: Path, stamp: str) -> None:
    if path.exists():
        backup = path.with_name(f"{path.name}.backup-{stamp}")
        if backup.exists():
            raise FileExistsError(f"Backup destination already exists: {backup}")
        shutil.copytree(path, backup)
        shutil.rmtree(path)

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the Bank Invoice PBIP report from MySQL.")
    parser.add_argument("--host", default=os.getenv("MYSQL_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MYSQL_PORT", "3306")))
    parser.add_argument("--user", default=os.getenv("MYSQL_USER", "root"))
    parser.add_argument("--database", default=os.getenv("MYSQL_DATABASE", "bank_invoice"))
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "powerbi")
    parser.add_argument("--name", default="bank_statement_invoice_reconciliation")
    return parser.parse_args()

def run_scaffold_pbip() -> dict[str, Any]:
    args = parse_args()
    password = os.getenv("MYSQL_PASSWORD")
    if password is None:
        password = getpass.getpass(f"MySQL password for {args.user}@{args.host}: ")

    engine, schemas, available = connect_and_inspect(
        args.host, args.port, args.user, password, args.database
    )
    try:
        tables = sorted(REQUIRED_TABLES)
        measures = measure_definitions(schemas)
        pages = build_pages(schemas, measures)

        root = args.output.resolve()
        name = args.name
        model_dir = root / f"{name}.SemanticModel"
        report_dir = root / f"{name}.Report"
        definition = model_dir / "definition"
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_existing(model_dir, stamp)
        backup_existing(report_dir, stamp)
        mysql_server = f"{args.host}:{args.port}" if args.port != 3306 else args.host
        pbip_file = root / f"{name}.pbip"
        if pbip_file.exists():
            shutil.copy2(pbip_file, pbip_file.with_name(f"{pbip_file.name}.backup-{stamp}"))

        write_json(pbip_file, {"version": "1.0",
                               "artifacts": [{"report": {"path": f"{name}.Report"}}],
                               "settings": {"enableAutoRecovery": True}})
        write_json(model_dir / "definition.pbism", {"version": "4.0", "settings": {}})
        write_utf8(definition / "database.tmdl", "database\n\tcompatibilityLevel: 1567")
        write_utf8(definition / "model.tmdl", tmdl_model(tables))
        write_utf8(definition / "relationships.tmdl", tmdl_relationships(schemas))
        for table in tables:
            write_utf8(definition / "tables" / f"{table}.tmdl",
                       build_table_tmdl(table, schemas[table], mysql_server, args.database))
        write_utf8(definition / "tables" / "_Measures.tmdl", tmdl_measures(measures))

        write_json(report_dir / "definition.pbir", {
            "version": "1.0",
            "datasetReference": {"byPath": {"path": f"../{name}.SemanticModel"},
                                 "byConnection": None},
        })
        sections = [section(i, PAGES[i], pages[i]) for i in range(len(PAGES))]
        report_config = {
            "version": REPORT_VERSION,
            "themeCollection": {"baseTheme": {"name": THEME_NAME,
                                               "version": REPORT_VERSION, "type": 2}},
            "activeSectionIndex": 0,
            "defaultDrillFilterOtherVisuals": True,
        }
        write_json(report_dir / "report.json", {
            "config": json.dumps(report_config, separators=(",", ":")),
            "layoutOptimization": 0,
            "sections": sections,
        })

        result = {
            "pbip_file": pbip_file, "semantic_model_dir": model_dir,
            "report_dir": report_dir, "pages_created": PAGES,
            "visual_count": sum(len(s["visualContainers"]) for s in sections),
            "model_tables": tables, "database": args.database,
            "measure_count": len(measures), "backup_suffix": stamp,
        }
        print(
            "\nPBIP GENERATION COMPLETE\n"
            f"Database: {args.database}\n"
            f"PBIP: {pbip_file}\n"
            f"Pages: {len(PAGES)}\n"
            f"Visual containers: {result['visual_count']}\n"
            f"Model tables: {', '.join(tables)}\n"
            f"DAX measures: {len(measures)}\n"
            f"Backups suffix: {stamp}"
        )
        print("\nNOTE: Currency slicers are page-specific. Do not combine different currencies "
              "into a single total without an agreed FX conversion.")
        return result
    finally:
        engine.dispose()

if __name__ == "__main__":
    run_scaffold_pbip()
