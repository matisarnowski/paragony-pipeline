"""Walidacja paragonów w Pythonie z użyciem decimal.Decimal."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from .config import DATE_END, DATE_START, SUM_TOLERANCE
from .normalize import clean_product_name, normalize_store, refine_category
from .schemas import ExtractedReceipt, ValidatedItem, ValidatedReceipt

TWO_PLACES = Decimal("0.01")
FOUR_PLACES = Decimal("0.0001")
ZERO = Decimal("0.00")

_DISCOUNT_LINE_RE = re.compile(
    r"\b(opust|rabat|promocj\w*|lidl\s*plus|kupon|znizk\w*|zniżk\w*|voucher)\b",
    re.IGNORECASE,
)


def to_decimal(value: object, places: Decimal = TWO_PLACES) -> Decimal:
    """Konwertuje liczbę na Decimal przez str() bez błędów binarnych float."""
    if value is None:
        return ZERO.quantize(places)
    try:
        dec = Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        return ZERO.quantize(places)
    return dec.quantize(places, rounding=ROUND_HALF_UP)


def to_qty_decimal(value: object) -> Decimal:
    """Konwertuje ilość/wagę na Decimal zachowując precyzję do 4 miejsc po przecinku."""
    dec = to_decimal(value, places=FOUR_PLACES)
    normalized = dec.normalize()
    if normalized == normalized.to_integral_value():
        return normalized.quantize(Decimal("1"))
    return normalized


def _parse_iso_date(raw_date: Optional[str]) -> Optional[date]:
    if not raw_date:
        return None
    cleaned = raw_date.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError:
        return None


def extract_photo_date_from_filename(filename: str) -> Optional[date]:
    """Wyodrębnia datę utworzenia zdjęcia lub e-paragonu z nazwy pliku."""
    m_ymd = re.search(r"(?<!\d)(202\d)[._-]?(\d{2})[._-]?(\d{2})(?!\d)", filename)
    if m_ymd:
        try:
            return date(int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3)))
        except ValueError:
            pass

    m_dmy = re.search(r"(?<!\d)(\d{2})\.(\d{2})\.(202\d)(?!\d)", filename)
    if m_dmy:
        try:
            return date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            pass

    m_biedra = re.fullmatch(r"(2[4-9])(\d{2})(\d{2})\d{10}\.pdf", filename, flags=re.IGNORECASE)
    if m_biedra:
        try:
            return date(2000 + int(m_biedra.group(1)), int(m_biedra.group(2)), int(m_biedra.group(3)))
        except ValueError:
            pass

    return None


def _sanity_check_date(
    parsed_date: Optional[date],
    photo_date: Optional[date],
    notes: list[str],
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> tuple[Optional[date], bool]:
    """Koryguje oczywiste zamiany DD/MM (np. 2026-04-12 -> 2026-12-04) względem daty zdjęcia."""
    if parsed_date is None or photo_date is None:
        return parsed_date, False

    if 1 <= parsed_date.day <= 12 and parsed_date.month != parsed_date.day:
        try:
            swapped = date(parsed_date.year, parsed_date.day, parsed_date.month)
        except ValueError:
            swapped = None

        if swapped is not None:
            orig_in_range = date_start <= parsed_date <= date_end
            swap_in_range = date_start <= swapped <= date_end
            orig_diff = (photo_date - parsed_date).days
            swap_diff = (photo_date - swapped).days

            should_swap = False
            if parsed_date > photo_date and swapped <= photo_date:
                should_swap = True
            elif swapped <= photo_date and 0 <= swap_diff < orig_diff:
                if (not orig_in_range and swap_in_range) or (orig_diff > 45 and swap_diff <= 21):
                    should_swap = True

            if should_swap:
                notes.append(
                    f"Korekta zamiany DD/MM względem zdjęcia ({photo_date.isoformat()}): "
                    f"{parsed_date.isoformat()} -> {swapped.isoformat()}"
                )
                parsed_date = swapped

    later_than_photo = parsed_date > photo_date
    return parsed_date, later_than_photo


def _is_orphan_discount_line(name: str, cena_jednostkowa: Decimal, wartosc_koncowa: Decimal) -> bool:
    if wartosc_koncowa < ZERO or cena_jednostkowa < ZERO:
        return True
    if _DISCOUNT_LINE_RE.search(name) and wartosc_koncowa <= ZERO:
        return True
    return False


def validate_receipt(
    raw: ExtractedReceipt,
    filename: str,
    file_hash: str,
    z_cache: bool,
    *,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> ValidatedReceipt:
    """Przelicza i waliduje pojedynczy paragon na Decimal (bez float)."""
    sklep = normalize_store(raw.sklep)
    suma_pln: Optional[Decimal] = (
        to_decimal(raw.suma_pln) if raw.suma_pln is not None else None
    )
    rabaty_ogolne = abs(to_decimal(raw.rabaty_ogolne))

    notes: list[str] = []
    if raw.uwagi and raw.uwagi.strip():
        notes.append(raw.uwagi.strip())

    raw_items: list[ValidatedItem] = []
    orphan_discounts: list[Decimal] = []

    for idx, item in enumerate(raw.pozycje, start=1):
        ilosc = to_qty_decimal(item.ilosc)
        cena = to_decimal(item.cena_jednostkowa)
        rabat = abs(to_decimal(item.rabat))
        wartosc = to_decimal(item.wartosc_koncowa)
        raw_name = " ".join((item.nazwa_produktu or "").split()) or f"Pozycja {idx}"

        if _is_orphan_discount_line(raw_name, cena, wartosc):
            discount_amt = abs(wartosc) if wartosc != ZERO else abs(cena)
            if discount_amt > ZERO:
                orphan_discounts.append(discount_amt)
            continue

        cleaned_name = clean_product_name(raw_name)
        refined_cat = refine_category(sklep, cleaned_name, item.kategoria)

        raw_items.append(
            ValidatedItem(
                nr_pozycji=len(raw_items) + 1,
                nazwa_produktu=cleaned_name,
                kategoria=refined_cat,
                ilosc=ilosc,
                cena_jednostkowa=cena,
                rabat=rabat,
                wartosc_koncowa=wartosc,
            )
        )

    if orphan_discounts:
        existing_item_discounts = {it.rabat for it in raw_items if it.rabat > ZERO}
        added_orphan = ZERO
        for d_amt in orphan_discounts:
            if d_amt not in existing_item_discounts and d_amt != rabaty_ogolne:
                added_orphan += d_amt
        if added_orphan > ZERO:
            candidate_total_with_orphan = (
                sum((it.wartosc_koncowa for it in raw_items), ZERO) - rabaty_ogolne - added_orphan
            ).quantize(TWO_PLACES)
            candidate_total_without = (
                sum((it.wartosc_koncowa for it in raw_items), ZERO) - rabaty_ogolne
            ).quantize(TWO_PLACES)
            if suma_pln is None or abs(candidate_total_with_orphan - suma_pln) < abs(candidate_total_without - suma_pln):
                rabaty_ogolne = (rabaty_ogolne + added_orphan).quantize(TWO_PLACES)
                notes.append(f"Uwzględniono osierocone linie rabatowe: -{added_orphan:.2f} PLN")

    corrected_items: list[ValidatedItem] = []
    any_discount_fix = False
    for it in raw_items:
        brutto = (it.ilosc * it.cena_jednostkowa).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        netto = (brutto - it.rabat).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        if (
            it.rabat > ZERO
            and abs(it.wartosc_koncowa - brutto) <= Decimal("0.02")
            and abs(it.wartosc_koncowa - netto) > Decimal("0.02")
            and netto >= ZERO
        ):
            any_discount_fix = True
            corrected_items.append(
                ValidatedItem(
                    nr_pozycji=it.nr_pozycji,
                    nazwa_produktu=it.nazwa_produktu,
                    kategoria=it.kategoria,
                    ilosc=it.ilosc,
                    cena_jednostkowa=it.cena_jednostkowa,
                    rabat=it.rabat,
                    wartosc_koncowa=netto,
                )
            )
        else:
            corrected_items.append(it)

    final_items = raw_items
    if any_discount_fix:
        raw_sum = (sum((it.wartosc_koncowa for it in raw_items), ZERO) - rabaty_ogolne).quantize(TWO_PLACES)
        fixed_sum = (sum((it.wartosc_koncowa for it in corrected_items), ZERO) - rabaty_ogolne).quantize(TWO_PLACES)
        if suma_pln is None or abs(fixed_sum - suma_pln) < abs(raw_sum - suma_pln):
            final_items = corrected_items
            notes.append("Skorygowano wartosc_koncowa pozycji o przypisany rabat.")

    rabaty_pozycji = sum((it.rabat for it in final_items), ZERO)
    rabaty_lacznie = (rabaty_pozycji + rabaty_ogolne).quantize(TWO_PLACES)
    suma_pozycji_pln = (sum((it.wartosc_koncowa for it in final_items), ZERO) - rabaty_ogolne).quantize(TWO_PLACES)

    roznica_pln: Optional[Decimal] = None
    if suma_pln is not None:
        roznica_pln = (suma_pozycji_pln - suma_pln).quantize(TWO_PLACES)

    reasons: list[str] = []
    if not raw.czytelny:
        reasons.append("NIECZYTELNY")
    if suma_pln is None:
        reasons.append("BRAK_SUMA_PLN")
    if len(final_items) == 0:
        reasons.append("BRAK_POZYCJI")
    if roznica_pln is not None and abs(roznica_pln) > SUM_TOLERANCE:
        reasons.append(f"ROZBIEZNOSC_SUMY({roznica_pln:+.2f} PLN)")

    raw_parsed_date = _parse_iso_date(raw.data)
    photo_date = extract_photo_date_from_filename(filename)
    parsed_date, later_than_photo = _sanity_check_date(
        raw_parsed_date,
        photo_date,
        notes,
        date_start=date_start,
        date_end=date_end,
    )

    normalized_date: Optional[str] = parsed_date.isoformat() if parsed_date else None
    if parsed_date is None:
        reasons.append("BRAK_LUB_BLEDNA_DATA")
    else:
        if later_than_photo and photo_date is not None:
            reasons.append(f"DATA_POZNIEJSZA_NIZ_ZDJECIE({parsed_date.isoformat()}>{photo_date.isoformat()})")
        if parsed_date < date_start or parsed_date > date_end:
            reasons.append(f"DATA_POZA_ZAKRESEM({parsed_date.isoformat()})")

    do_sprawdzenia = len(reasons) > 0
    status = "DO_SPRAWDZENIA" if do_sprawdzenia else "OK"

    return ValidatedReceipt(
        nazwa_pliku=filename,
        hash_pliku=file_hash,
        data=normalized_date,
        sklep=sklep,
        pozycje=final_items,
        rabaty_ogolne=rabaty_ogolne,
        rabaty_lacznie=rabaty_lacznie,
        suma_pozycji_pln=suma_pozycji_pln,
        suma_pln=suma_pln,
        roznica_pln=roznica_pln,
        czytelny=bool(raw.czytelny),
        do_sprawdzenia=do_sprawdzenia,
        status_walidacji=status,
        powod_sprawdzenia=reasons,
        uwagi=" | ".join(notes),
        z_cache=z_cache,
    )


def revalidate_date_range(
    receipts: list[ValidatedReceipt],
    date_start: date,
    date_end: date,
) -> None:
    """Aktualizuje flagi DATA_POZA_ZAKRESEM po zmianie filtra dat w GUI bez ponownego API."""
    for rec in receipts:
        rec.powod_sprawdzenia = [
            r for r in rec.powod_sprawdzenia if not r.startswith("DATA_POZA_ZAKRESEM(")
        ]
        parsed = _parse_iso_date(rec.data)
        if parsed is not None and (parsed < date_start or parsed > date_end):
            rec.powod_sprawdzenia.append(f"DATA_POZA_ZAKRESEM({parsed.isoformat()})")
        rec.do_sprawdzenia = len(rec.powod_sprawdzenia) > 0
        rec.status_walidacji = "DO_SPRAWDZENIA" if rec.do_sprawdzenia else "OK"


def flag_potential_duplicates(receipts: list[ValidatedReceipt]) -> None:
    """Wykrywa potencjalne duplikaty paragonów (ta sama data, sklep, suma i zbliżona liczba pozycji)."""
    # Usuń stare flagi duplikatów przed ponownym przeliczeniem
    for rec in receipts:
        rec.powod_sprawdzenia = [
            r for r in rec.powod_sprawdzenia if not r.startswith("POTENCJALNY_DUPLIKAT(")
        ]

    groups: dict[tuple[str, str, Decimal], list[ValidatedReceipt]] = defaultdict(list)
    for rec in receipts:
        if rec.data and rec.suma_pln is not None and rec.suma_pln > ZERO:
            groups[(rec.data, rec.sklep, rec.suma_pln)].append(rec)

    for _, group in groups.items():
        if len(group) < 2:
            continue
        ordered = sorted(
            group,
            key=lambda r: (
                r.nazwa_pliku.startswith("original_"),
                bool(re.search(r"\(\d+\)", r.nazwa_pliku)),
                len(r.nazwa_pliku),
                r.nazwa_pliku,
            ),
        )
        primary = ordered[0]
        for dup in ordered[1:]:
            if abs(len(dup.pozycje) - len(primary.pozycje)) <= 1:
                reason = f"POTENCJALNY_DUPLIKAT({primary.nazwa_pliku})"
                if reason not in dup.powod_sprawdzenia:
                    dup.powod_sprawdzenia.append(reason)

    for rec in receipts:
        rec.do_sprawdzenia = len(rec.powod_sprawdzenia) > 0
        rec.status_walidacji = "DO_SPRAWDZENIA" if rec.do_sprawdzenia else "OK"


def is_potential_duplicate(rec: ValidatedReceipt) -> bool:
    """Zwraca True jeśli paragon został oznaczony jako potencjalny duplikat."""
    return any(r.startswith("POTENCJALNY_DUPLIKAT(") for r in rec.powod_sprawdzenia)


def is_date_in_range(
    rec: ValidatedReceipt,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> bool:
    """Zwraca True wyłącznie jeśli data paragonu mieści się w zadanym zakresie."""
    parsed = _parse_iso_date(rec.data)
    if parsed is None:
        return False
    return date_start <= parsed <= date_end


def is_in_analysis_scope(
    rec: ValidatedReceipt,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> bool:
    """Określa, czy paragon wchodzi do głównych statystyk, wykresów i arkuszy raportowych."""
    if is_potential_duplicate(rec):
        return False
    if not is_date_in_range(rec, date_start=date_start, date_end=date_end):
        return False
    return rec.suma_pln is not None or (rec.czytelny and len(rec.pozycje) > 0)


def receipt_effective_total(rec: ValidatedReceipt) -> Decimal:
    """Zwraca kwotę paragonu używaną w agregatach."""
    if rec.suma_pln is not None:
        return rec.suma_pln
    return rec.suma_pozycji_pln


def list_months_in_range(date_start: date, date_end: date) -> list[tuple[str, str]]:
    """Zwraca listę (kod_YYYY_MM, czytelna_polska_etykieta) obejmującą podany zakres dat."""
    polish_months = {
        1: ("Styczeń", "I"),
        2: ("Luty", "II"),
        3: ("Marzec", "III"),
        4: ("Kwiecień", "IV"),
        5: ("Maj", "V"),
        6: ("Czerwiec", "VI"),
        7: ("Lipiec", "VII"),
        8: ("Sierpień", "VIII"),
        9: ("Wrzesień", "IX"),
        10: ("Październik", "X"),
        11: ("Listopad", "XI"),
        12: ("Grudzień", "XII"),
    }
    if date_end < date_start:
        return []

    result: list[tuple[str, str]] = []
    year, month = date_start.year, date_start.month
    while (year, month) <= (date_end.year, date_end.month):
        m_name, roman = polish_months[month]
        ym = f"{year:04d}-{month:02d}"
        if year == date_end.year and month == date_end.month and date_end.day < 28:
            label = f"{m_name} {year} ({roman}, 01–{date_end.day:02d}.{month:02d})"
        else:
            label = f"{m_name} {year} ({roman})"
        result.append((ym, label))
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1
    return result
