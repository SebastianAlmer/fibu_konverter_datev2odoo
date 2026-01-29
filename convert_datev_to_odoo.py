#!/usr/bin/env python3
"""
Convert DATEV DTVF payroll export CSV to Odoo journal entry CSV.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


EXPECTED_FIELDS = [
    "Umsatz",
    "S/H",
    "Kto",
    "Gegenkonto",
    "Belegdatum",
    "Belegfeld 1",
    "Belegfeld 2",
    "Butext",
    "KOST1",
]


@dataclass
class DtvfRow:
    amount_raw: str
    amount: Decimal
    sh: str
    konto: str
    gegenkonto: str
    belegdatum: str
    belegfeld1: str
    belegfeld2: str
    butext: str
    kost1: str
    row_index: int


@dataclass
class MappingEntry:
    name: str
    code: str
    internal_id: str


DEFAULT_ODOO_COLUMNS = [
    "Reference",
    "Date",
    "Journal*",
    "Journal Items/Account*",
    "Journal Items/Partner",
    "Journal Items/Label",
    "Journal Items/Analytic Distribution",
    "Journal Items/Debit",
    "Journal Items/Credit",
]


def parse_amount(raw: str) -> Decimal:
    s = raw.strip()
    if not s:
        raise ValueError("Leerer Betrag")
    s = s.replace(".", "").replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"Ungültiger Betrag: {raw!r}") from exc


def parse_date(belegfeld1: str, belegdatum: str) -> date:
    bf1 = belegfeld1.strip()
    bd = belegdatum.strip()

    if bd.isdigit() and len(bd) == 8:
        # YYYYMMDD
        return date(int(bd[0:4]), int(bd[4:6]), int(bd[6:8]))

    if bd.isdigit() and len(bd) == 6:
        # Heuristik: falls YYYYMM, nutze letzten Tag des Monats? -> hier YYMMDD oder YYYYMM?
        # Wir nehmen YYMMDD, wenn nicht mit 20.. beginnt.
        if bd.startswith("20"):
            return date(int(bd[0:4]), int(bd[4:6]), 1)
        return date(2000 + int(bd[0:2]), int(bd[2:4]), int(bd[4:6]))

    if bd.isdigit() and len(bd) == 4 and bf1.isdigit() and len(bf1) == 6:
        # ddmm + yyyymm
        day = int(bd[0:2])
        month = int(bd[2:4])
        year = int(bf1[0:4])
        return date(year, month, day)

    # Fallback: falls nur Belegfeld1 (yyyymm) vorhanden ist -> erster Tag im Monat
    if bf1.isdigit() and len(bf1) == 6:
        return date(int(bf1[0:4]), int(bf1[4:6]), 1)

    raise ValueError(f"Datum nicht ableitbar: Belegfeld1={belegfeld1!r}, Belegdatum={belegdatum!r}")


def load_mapping(path: Path) -> Tuple[Dict[str, MappingEntry], Optional[MappingEntry]]:
    mapping: Dict[str, MappingEntry] = {}
    default_entry: Optional[MappingEntry] = None

    if not path.exists():
        return mapping, default_entry

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            kost1 = (row.get("kost1") or "").strip()
            name = (row.get("odoo_analytic_name") or "").strip()
            code = (row.get("odoo_analytic_code") or "").strip()
            internal_id = (row.get("odoo_analytic_id") or "").strip()
            entry = MappingEntry(name=name, code=code, internal_id=internal_id)
            if kost1 == "":
                default_entry = entry
            else:
                mapping[kost1] = entry

    return mapping, default_entry


def load_header_file(path: Path) -> List[str]:
    if not path.exists():
        raise ValueError(f"Header-Datei nicht gefunden: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError(f"Header-Datei ist leer: {path}") from exc
    header = [h.strip() for h in header if h.strip()]
    if not header:
        raise ValueError(f"Keine Spalten in Header-Datei: {path}")
    return header


def resolve_analytic(
    kost1: str,
    mapping: Dict[str, MappingEntry],
    default_entry: Optional[MappingEntry],
    value_mode: str,
) -> str:
    entry = mapping.get(kost1) or default_entry
    if not entry:
        return ""

    if value_mode == "name":
        return entry.name
    if value_mode == "code":
        return entry.code
    if value_mode == "id":
        return entry.internal_id

    # name_or_code
    return entry.name or entry.code


def parse_prefixes(raw: str) -> List[str]:
    return [p.strip() for p in raw.split(",") if p.strip()]


def account_allows_analytic(account: str, prefixes: List[str]) -> bool:
    return any(account.startswith(p) for p in prefixes)


def format_analytic_value(base_value: str, fmt: str, percent: str) -> str:
    if not base_value:
        return ""
    if fmt == "distribution_json":
        return f'{{\"{base_value}\": {percent}}}'
    if fmt == "distribution":
        return f"{base_value}: {percent}%"
    return base_value


def read_dtvf(path: Path, encoding: str) -> Tuple[List[str], List[DtvfRow]]:
    rows: List[DtvfRow] = []

    with path.open("r", encoding=encoding, newline="") as f:
        reader = csv.reader(f, delimiter=";", quotechar='"')
        try:
            meta = next(reader)
            header = next(reader)
        except StopIteration as exc:
            raise ValueError("DATEV-Datei ist leer oder unvollständig") from exc

        idx = {name: i for i, name in enumerate(header)}
        missing = [name for name in EXPECTED_FIELDS if name not in idx]
        if missing:
            raise ValueError(f"Fehlende Spalten im DATEV-Export: {missing}")

        for i, row in enumerate(reader, start=1):
            if not row or len(row) < len(header):
                continue
            rows.append(
                DtvfRow(
                    amount_raw=row[idx["Umsatz"]].strip(),
                    amount=parse_amount(row[idx["Umsatz"]]),
                    sh=row[idx["S/H"]].strip().upper(),
                    konto=row[idx["Kto"]].strip(),
                    gegenkonto=row[idx["Gegenkonto"]].strip(),
                    belegdatum=row[idx["Belegdatum"]].strip(),
                    belegfeld1=row[idx["Belegfeld 1"]].strip(),
                    belegfeld2=row[idx["Belegfeld 2"]].strip(),
                    butext=row[idx["Butext"]].strip(),
                    kost1=row[idx["KOST1"]].strip(),
                    row_index=i,
                )
            )

    return meta, rows


def build_reference(base: str, group: str, key: str, index: int) -> str:
    if group == "file":
        return base
    if group == "kost1":
        suffix = key if key else "(ohne KOST1)"
        return f"{base} KST {suffix}"
    if group == "row":
        return f"{base} #{index:04d}"
    return base


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Konvertiert DATEV DTVF CSV in Odoo Journal-Import CSV.")
    parser.add_argument("input", help="Pfad zur DATEV DTVF CSV")
    parser.add_argument("-o", "--output", help="Zielpfad CSV (UTF-8)")
    parser.add_argument("--journal", default="Payroll", help="Odoo Journalname")
    parser.add_argument("--group", choices=["file", "kost1", "row"], default="file",
                        help="Gruppierung: file (eine Buchung), kost1, row")
    parser.add_argument("--reference", help="Basis-Referenz (sonst aus DATEV-Metadaten)")
    parser.add_argument("--encoding", default="cp1252", help="Encoding der DATEV-Datei")
    parser.add_argument("--output-delimiter", default=",", help="CSV-Delimiter für Odoo")
    parser.add_argument("--output-mode", choices=["odoo", "source"], default="odoo",
                        help="Ausgabeformat: odoo (Journal-Import) oder source (DATEV-Spaltenauszug)")
    parser.add_argument("--source-headers", choices=["datev", "odoo"], default="odoo",
                        help="Spaltennamen im source-Output (datev oder odoo)")
    parser.add_argument("--odoo-columns-file",
                        help="CSV-Datei mit Odoo-Headerzeile (überschreibt Standardspalten)")

    parser.add_argument("--mapping", help="KOST1 Mapping CSV (kost1_mapping.csv)")
    parser.add_argument("--kst-mode", choices=["none", "direct", "mapping"], default="mapping",
                        help="Kostenstellen: none (ohne), direct (KOST1 direkt), mapping (KOST1 via Mapping)")
    parser.add_argument("--analytic-column", help="Spaltenname für Analytic Account/Distribution")
    parser.add_argument("--analytic-value", choices=["name", "code", "id", "name_or_code"],
                        default="name_or_code",
                        help="Wert für Analytic Mapping (Name/Code/ID)")
    parser.add_argument("--analytic-format", choices=["auto", "value", "distribution", "distribution_json"],
                        default="auto",
                        help="Ausgabeformat für Analytic-Spalte (auto=value/distribution je nach Spaltenname)")
    parser.add_argument("--analytic-percent", default="100",
                        help="Prozentwert für Analytic Distribution (z. B. 100)")
    parser.add_argument("--no-analytic", action="store_true",
                        help="Keine Analytic-Spalte ausgeben, auch wenn Mapping vorhanden")
    parser.add_argument("--analytic-account-prefixes", default="4,5,6,7,8",
                        help="Kontenpräfixe, die Kostenstellen bekommen (z. B. 4,5,6,7,8)")

    args = parser.parse_args()
    analytic_prefixes = parse_prefixes(args.analytic_account_prefixes)

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Datei nicht gefunden: {input_path}", file=sys.stderr)
        return 2

    default_mapping = Path("KST Mapping") / "kost1_mapping.csv"
    mapping_path = Path(args.mapping) if args.mapping else (default_mapping if default_mapping.exists() else None)

    mapping: Dict[str, MappingEntry] = {}
    default_entry: Optional[MappingEntry] = None
    if args.kst_mode == "mapping":
        if not mapping_path:
            print("KST-Mapping gewählt, aber keine Mapping-Datei gefunden.", file=sys.stderr)
            return 2
        mapping, default_entry = load_mapping(mapping_path)

    meta, rows = read_dtvf(input_path, args.encoding)
    if not rows:
        print("Keine Buchungszeilen gefunden.", file=sys.stderr)
        return 1

    base_reference = (args.reference or (meta[16].strip() if len(meta) > 16 else "")
                      or input_path.stem)

    # Gruppieren
    grouped: "OrderedDict[str, List[DtvfRow]]" = OrderedDict()
    for r in rows:
        if args.group == "file":
            key = "ALL"
        elif args.group == "kost1":
            key = r.kost1
        else:  # row
            key = f"ROW-{r.row_index}"
        grouped.setdefault(key, []).append(r)

    # Spalten definieren
    if args.output_mode == "source":
        if args.source_headers == "datev":
            header = [
                "Umsatz",
                "S/H",
                "Kto",
                "Gegenkonto",
                "Belegdatum",
                "Belegfeld 1",
                "Belegfeld 2",
                "Butext",
                "KOST1",
                "Datum",
            ]
            source_use_odoo_headers = False
        else:
            header = [
                "Buchungszeilen/Betrag",
                "Buchungszeilen/Soll/Haben",
                "Buchungszeilen/Konto",
                "Buchungszeilen/Gegenkonto",
                "Belegdatum",
                "Belegfeld 1",
                "Belegfeld 2",
                "Buchungszeilen/Bezeichnung",
                "Buchungszeilen/Kostenverteilung",
                "Datum",
            ]
            source_use_odoo_headers = True
        analytic_column = None
    else:
        if args.odoo_columns_file:
            header = load_header_file(Path(args.odoo_columns_file))
        else:
            header = DEFAULT_ODOO_COLUMNS.copy()
            if args.kst_mode == "none":
                header = [h for h in header if h != "Journal Items/Analytic Distribution"]

        analytic_column = None
        if not args.no_analytic and args.kst_mode != "none":
            if args.analytic_column:
                analytic_column = args.analytic_column
            else:
                # Default-Name, falls nicht explizit gesetzt
                analytic_column = "Journal Items/Analytic Distribution"

        # Falls Header angepasst ist, muss Analytic-Spalte explizit enthalten sein
        if analytic_column and analytic_column not in header:
            header.append(analytic_column)

    if args.output:
        output_path = Path(args.output)
    else:
        output_dir = Path("Odoo import")
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / f"{input_path.stem}_odoo.csv"

    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, delimiter=args.output_delimiter)
        writer.writerow(header)

        if args.output_mode == "source":
            for r in rows:
                try:
                    derived_date = parse_date(r.belegfeld1, r.belegdatum).isoformat()
                except ValueError:
                    derived_date = ""
                analytic_value = ""
                if source_use_odoo_headers and args.kst_mode != "none":
                    if args.kst_mode == "direct":
                        base_value = r.kost1
                    else:
                        base_value = resolve_analytic(r.kost1, mapping, default_entry, args.analytic_value)
                    fmt = args.analytic_format
                    if fmt == "auto":
                        fmt = "distribution_json"
                    if fmt in ("distribution", "distribution_json"):
                        if base_value:
                            if fmt == "distribution_json":
                                analytic_value = f'{{\"{base_value}\": {args.analytic_percent}}}'
                            else:
                                analytic_value = f"{base_value}: {args.analytic_percent}%"
                        else:
                            analytic_value = ""
                    else:
                        analytic_value = base_value
                writer.writerow([
                    r.amount_raw,
                    r.sh,
                    r.konto,
                    r.gegenkonto,
                    r.belegdatum,
                    r.belegfeld1,
                    r.belegfeld2,
                    r.butext,
                    analytic_value if source_use_odoo_headers else r.kost1,
                    derived_date,
                ])
            print(f"OK: {output_path}")
            return 0

        group_index = 0
        for key, group_rows in grouped.items():
            group_index += 1
            # Referenz/Datum aus der ersten Zeile der Gruppe
            first_row = group_rows[0]
            ref = build_reference(base_reference, args.group, first_row.kost1, group_index)
            group_date = parse_date(first_row.belegfeld1, first_row.belegdatum)

            first_line_in_group = True
            for r in group_rows:
                amount = r.amount
                sh = r.sh
                konto = r.konto
                gegenkonto = r.gegenkonto

                if amount < 0:
                    amount = -amount
                    sh = "H" if sh == "S" else "S"

                if sh not in ("S", "H"):
                    raise ValueError(f"Unbekanntes S/H-Kennzeichen: {r.sh!r} (Zeile {r.row_index})")

                if sh == "S":
                    debit_account = konto
                    credit_account = gegenkonto
                else:
                    debit_account = gegenkonto
                    credit_account = konto

                # Analytic value (prepared once, applied per line based on account prefix)
                analytic_value = ""
                if analytic_column and args.kst_mode != "none":
                    if args.kst_mode == "direct":
                        base_value = r.kost1
                    else:
                        base_value = resolve_analytic(r.kost1, mapping, default_entry, args.analytic_value)
                    fmt = args.analytic_format
                    if fmt == "auto":
                        col_lower = analytic_column.lower()
                        if "distribution" in col_lower or "kostenverteilung" in col_lower:
                            fmt = "distribution"
                        else:
                            fmt = "value"
                    analytic_value = format_analytic_value(base_value, fmt, args.analytic_percent)

                debit_amount = f"{amount.quantize(Decimal('0.01'))}"
                credit_amount = debit_amount

                def write_line(account: str, debit: str, credit: str) -> None:
                    nonlocal first_line_in_group
                    row_values = {
                        "Reference": ref if first_line_in_group else "",
                        "Date": group_date.isoformat() if first_line_in_group else "",
                        "Journal*": args.journal if first_line_in_group else "",
                        "Journal Items/Account*": account,
                        "Journal Items/Partner": "",
                        "Journal Items/Label": r.butext,
                        "Journal Items/Debit": debit,
                        "Journal Items/Credit": credit,
                    }
                    if analytic_column and args.kst_mode != "none" and account_allows_analytic(account, analytic_prefixes):
                        row_values[analytic_column] = analytic_value
                    writer.writerow([row_values.get(col, "") for col in header])
                    first_line_in_group = False

                write_line(debit_account, debit_amount, "")
                write_line(credit_account, "", credit_amount)

    print(f"OK: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
