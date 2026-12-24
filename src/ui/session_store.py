"""Lokalna trwałość wyników ostatniej sesji w katalogu danych aplikacji (bez żadnych sekretów)."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path

from ..schemas import ValidatedItem, ValidatedReceipt


def _receipt_to_dict(rec: ValidatedReceipt) -> dict[str, object]:
    return {
        "nazwa_pliku": rec.nazwa_pliku,
        "hash_pliku": rec.hash_pliku,
        "data": rec.data,
        "sklep": rec.sklep,
        "rabaty_ogolne": str(rec.rabaty_ogolne),
        "rabaty_lacznie": str(rec.rabaty_lacznie),
        "suma_pozycji_pln": str(rec.suma_pozycji_pln),
        "suma_pln": str(rec.suma_pln) if rec.suma_pln is not None else None,
        "roznica_pln": str(rec.roznica_pln) if rec.roznica_pln is not None else None,
        "czytelny": rec.czytelny,
        "do_sprawdzenia": rec.do_sprawdzenia,
        "status_walidacji": rec.status_walidacji,
        "powod_sprawdzenia": list(rec.powod_sprawdzenia),
        "uwagi": rec.uwagi,
        "z_cache": rec.z_cache,
        "pozycje": [
            {
                "nr_pozycji": it.nr_pozycji,
                "nazwa_produktu": it.nazwa_produktu,
                "kategoria": it.kategoria,
                "ilosc": str(it.ilosc),
                "cena_jednostkowa": str(it.cena_jednostkowa),
                "rabat": str(it.rabat),
                "wartosc_koncowa": str(it.wartosc_koncowa),
            }
            for it in rec.pozycje
        ],
    }


def _dict_to_receipt(data: dict[str, object]) -> ValidatedReceipt:
    raw_items = data.get("pozycje") or []
    items = [
        ValidatedItem(
            nr_pozycji=int(it["nr_pozycji"]),  # type: ignore[index]
            nazwa_produktu=str(it["nazwa_produktu"]),  # type: ignore[index]
            kategoria=str(it["kategoria"]),  # type: ignore[index]
            ilosc=Decimal(str(it["ilosc"])),  # type: ignore[index]
            cena_jednostkowa=Decimal(str(it["cena_jednostkowa"])),  # type: ignore[index]
            rabat=Decimal(str(it["rabat"])),  # type: ignore[index]
            wartosc_koncowa=Decimal(str(it["wartosc_koncowa"])),  # type: ignore[index]
        )
        for it in raw_items  # type: ignore[union-attr]
    ]
    return ValidatedReceipt(
        nazwa_pliku=str(data["nazwa_pliku"]),
        hash_pliku=str(data["hash_pliku"]),
        data=str(data["data"]) if data.get("data") else None,
        sklep=str(data["sklep"]),
        pozycje=items,
        rabaty_ogolne=Decimal(str(data.get("rabaty_ogolne", "0.00"))),
        rabaty_lacznie=Decimal(str(data.get("rabaty_lacznie", "0.00"))),
        suma_pozycji_pln=Decimal(str(data.get("suma_pozycji_pln", "0.00"))),
        suma_pln=Decimal(str(data["suma_pln"])) if data.get("suma_pln") is not None else None,
        roznica_pln=Decimal(str(data["roznica_pln"])) if data.get("roznica_pln") is not None else None,
        czytelny=bool(data.get("czytelny", True)),
        do_sprawdzenia=bool(data.get("do_sprawdzenia", False)),
        status_walidacji=str(data.get("status_walidacji", "OK")),
        powod_sprawdzenia=[str(x) for x in (data.get("powod_sprawdzenia") or [])],  # type: ignore[union-attr]
        uwagi=str(data.get("uwagi", "")),
        z_cache=bool(data.get("z_cache", True)),
    )


def save_session_receipts(state_file: Path, receipts: list[ValidatedReceipt]) -> None:
    """Zapisuje atomowo ostatnio przetworzone paragony w `state_file`."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {"receipts": [_receipt_to_dict(r) for r in receipts]}
    tmp_path = state_file.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_path, state_file)


def load_session_receipts(state_file: Path) -> list[ValidatedReceipt]:
    """Wczytuje ostatnio przetworzone paragony, jeśli plik sesji istnieje i jest poprawny."""
    if not state_file.is_file():
        return []
    try:
        payload = json.loads(state_file.read_text(encoding="utf-8"))
        rows = payload.get("receipts") or []
        return [_dict_to_receipt(r) for r in rows]
    except Exception:
        return []
