"""Eksport zwalidowanych danych do plików CSV."""

from __future__ import annotations

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from .config import DATE_END, DATE_START
from .schemas import ValidatedReceipt
from .validator import is_in_analysis_scope


def _fmt_money(val: Optional[Decimal]) -> str:
    if val is None:
        return ""
    return f"{val:.2f}"


def _fmt_qty(val: Decimal) -> str:
    return format(val, "f")


def export_csvs(
    receipts: list[ValidatedReceipt],
    output_dir: Path,
    *,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> dict[str, Path]:
    """Zapisuje paragony.csv, pozycje.csv oraz do_sprawdzenia.csv (UTF-8 z BOM)."""
    output_dir.mkdir(parents=True, exist_ok=True)

    paragony_path = output_dir / "paragony.csv"
    pozycje_path = output_dir / "pozycje.csv"
    do_sprawdzenia_path = output_dir / "do_sprawdzenia.csv"

    with paragony_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "nazwa_pliku",
            "hash_pliku",
            "data",
            "sklep",
            "liczba_pozycji",
            "suma_pozycji_pln",
            "rabaty_lacznie_pln",
            "suma_pln",
            "roznica_pln",
            "czytelny",
            "w_zakresie_raportu",
            "status_walidacji",
            "powod_sprawdzenia",
            "uwagi",
        ])
        for rec in receipts:
            writer.writerow([
                rec.nazwa_pliku,
                rec.hash_pliku,
                rec.data or "",
                rec.sklep,
                len(rec.pozycje),
                _fmt_money(rec.suma_pozycji_pln),
                _fmt_money(rec.rabaty_lacznie),
                _fmt_money(rec.suma_pln),
                _fmt_money(rec.roznica_pln),
                "true" if rec.czytelny else "false",
                "true" if is_in_analysis_scope(rec, date_start=date_start, date_end=date_end) else "false",
                rec.status_walidacji,
                "; ".join(rec.powod_sprawdzenia),
                rec.uwagi,
            ])

    with pozycje_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "nazwa_pliku",
            "data",
            "sklep",
            "nr_pozycji",
            "nazwa_produktu",
            "kategoria",
            "ilosc",
            "cena_jednostkowa",
            "rabat",
            "wartosc_koncowa",
        ])
        for rec in receipts:
            for item in rec.pozycje:
                writer.writerow([
                    rec.nazwa_pliku,
                    rec.data or "",
                    rec.sklep,
                    item.nr_pozycji,
                    item.nazwa_produktu,
                    item.kategoria,
                    _fmt_qty(item.ilosc),
                    _fmt_money(item.cena_jednostkowa),
                    _fmt_money(item.rabat),
                    _fmt_money(item.wartosc_koncowa),
                ])

    flagged = [rec for rec in receipts if rec.do_sprawdzenia]
    with do_sprawdzenia_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([
            "nazwa_pliku",
            "data",
            "sklep",
            "suma_pozycji_pln",
            "suma_pln",
            "roznica_pln",
            "czytelny",
            "powod_sprawdzenia",
            "uwagi",
        ])
        for rec in flagged:
            writer.writerow([
                rec.nazwa_pliku,
                rec.data or "",
                rec.sklep,
                _fmt_money(rec.suma_pozycji_pln),
                _fmt_money(rec.suma_pln),
                _fmt_money(rec.roznica_pln),
                "true" if rec.czytelny else "false",
                "; ".join(rec.powod_sprawdzenia),
                rec.uwagi,
            ])

    return {
        "paragony": paragony_path,
        "pozycje": pozycje_path,
        "do_sprawdzenia": do_sprawdzenia_path,
    }
