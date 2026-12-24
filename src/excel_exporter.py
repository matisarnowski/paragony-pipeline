"""Eksport raportu do pliku Excel (.xlsx) z formułami SUMIF/COUNTIF i natywnymi wykresami."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .config import ALLOWED_CATEGORIES, CATEGORY_LABELS, DATE_END, DATE_START
from .normalize import normalize_product_name
from .schemas import ValidatedReceipt
from .validator import is_in_analysis_scope, list_months_in_range, receipt_effective_total

MONEY_FMT = '#,##0.00 "zł"'
PCT_FMT = "0.0%"
QTY_FMT = "0.###"
DATE_FMT = "yyyy-mm-dd"

_HEADER_FILL = PatternFill("solid", fgColor="1E293B")
_SUBHEADER_FILL = PatternFill("solid", fgColor="334155")
_TOTAL_FILL = PatternFill("solid", fgColor="E2E8F0")
_HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
_TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="0F172A")
_SECTION_FONT = Font(name="Calibri", size=11, bold=True, color="1E293B")
_BOLD_FONT = Font(name="Calibri", size=11, bold=True, color="0F172A")
_THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _to_float(val: Optional[Decimal]) -> Optional[float]:
    if val is None:
        return None
    return float(val)


def _to_date_obj(raw: Optional[str]) -> Optional[date]:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _style_header_row(ws, row_idx: int, num_cols: int, fill: PatternFill = _HEADER_FILL) -> None:
    for col_idx in range(1, num_cols + 1):
        cell = ws.cell(row=row_idx, column=col_idx)
        cell.fill = fill
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _THIN_BORDER


def _autofit_columns(ws, min_width: int = 10, max_width: int = 44) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            val = cell.value
            if val is None:
                continue
            s = str(val)
            if s.startswith("="):
                s = "123 456,78 zł"
            longest = max(longest, len(s))
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 4))


def export_excel(
    receipts: list[ValidatedReceipt],
    output_dir: Path,
    *,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> Path:
    """Tworzy output/raport_zakupy_2026_10_12.xlsx z 4 arkuszami, formułami i wykresami."""
    output_dir.mkdir(parents=True, exist_ok=True)
    xlsx_path = output_dir / "raport_zakupy_2026_10_12.xlsx"

    included = [r for r in receipts if is_in_analysis_scope(r, date_start=date_start, date_end=date_end)]
    anomalies = [
        r for r in receipts if r.do_sprawdzenia or not is_in_analysis_scope(r, date_start=date_start, date_end=date_end)
    ]

    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Podsumowanie"
    ws_par = wb.create_sheet("Paragony")
    ws_poz = wb.create_sheet("Pozycje")
    ws_anom = wb.create_sheet("Anomalie_i_poza_zakresem")

    # Arkusz 2: Paragony (wyłącznie w zakresie raportu)
    par_headers = [
        "nazwa_pliku",
        "data",
        "miesiac",
        "sklep",
        "liczba_pozycji",
        "kwota_do_analizy_pln",
        "rabaty_lacznie_pln",
        "suma_pozycji_pln",
        "suma_pln",
        "roznica_pln",
        "status_walidacji",
        "uwagi",
    ]
    ws_par.append(par_headers)
    _style_header_row(ws_par, 1, len(par_headers))
    ws_par.freeze_panes = "A2"

    for rec in included:
        dt_obj = _to_date_obj(rec.data)
        ym = rec.data[:7] if rec.data else ""
        eff = receipt_effective_total(rec)
        ws_par.append([
            rec.nazwa_pliku,
            dt_obj,
            ym,
            rec.sklep,
            len(rec.pozycje),
            _to_float(eff),
            _to_float(rec.rabaty_lacznie),
            _to_float(rec.suma_pozycji_pln),
            _to_float(rec.suma_pln),
            _to_float(rec.roznica_pln),
            rec.status_walidacji,
            rec.uwagi,
        ])
        r_idx = ws_par.max_row
        ws_par.cell(r_idx, 2).number_format = DATE_FMT
        for c_idx in (6, 7, 8, 9, 10):
            if ws_par.cell(r_idx, c_idx).value is not None:
                ws_par.cell(r_idx, c_idx).number_format = MONEY_FMT

    p_end = max(2, ws_par.max_row)
    ws_par.auto_filter.ref = f"A1:L{p_end}"
    _autofit_columns(ws_par)

    # Arkusz 3: Pozycje
    poz_headers = [
        "nazwa_pliku",
        "data",
        "miesiac",
        "sklep",
        "nazwa_produktu",
        "kategoria",
        "ilosc",
        "cena_jednostkowa",
        "rabat",
        "wartosc_koncowa",
    ]
    ws_poz.append(poz_headers)
    _style_header_row(ws_poz, 1, len(poz_headers))
    ws_poz.freeze_panes = "A2"

    for rec in included:
        dt_obj = _to_date_obj(rec.data)
        ym = rec.data[:7] if rec.data else ""
        for item in rec.pozycje:
            ws_poz.append([
                rec.nazwa_pliku,
                dt_obj,
                ym,
                rec.sklep,
                item.nazwa_produktu,
                item.kategoria,
                _to_float(item.ilosc),
                _to_float(item.cena_jednostkowa),
                _to_float(item.rabat),
                _to_float(item.wartosc_koncowa),
            ])
            r_idx = ws_poz.max_row
            ws_poz.cell(r_idx, 2).number_format = DATE_FMT
            ws_poz.cell(r_idx, 7).number_format = QTY_FMT
            for c_idx in (8, 9, 10):
                ws_poz.cell(r_idx, c_idx).number_format = MONEY_FMT

    i_end = max(2, ws_poz.max_row)
    ws_poz.auto_filter.ref = f"A1:J{i_end}"
    _autofit_columns(ws_poz)

    # Arkusz 4: Anomalie_i_poza_zakresem
    anom_headers = [
        "nazwa_pliku",
        "data",
        "sklep",
        "suma_pozycji_pln",
        "suma_pln",
        "roznica_pln",
        "czytelny",
        "w_zakresie_raportu",
        "powod_sprawdzenia",
        "uwagi",
    ]
    ws_anom.append(anom_headers)
    _style_header_row(ws_anom, 1, len(anom_headers))
    ws_anom.freeze_panes = "A2"

    for rec in anomalies:
        dt_obj = _to_date_obj(rec.data)
        in_scope = is_in_analysis_scope(rec, date_start=date_start, date_end=date_end)
        ws_anom.append([
            rec.nazwa_pliku,
            dt_obj if dt_obj is not None else (rec.data or ""),
            rec.sklep,
            _to_float(rec.suma_pozycji_pln),
            _to_float(rec.suma_pln),
            _to_float(rec.roznica_pln),
            "tak" if rec.czytelny else "nie",
            "tak" if in_scope else "nie",
            "; ".join(rec.powod_sprawdzenia),
            rec.uwagi,
        ])
        r_idx = ws_anom.max_row
        if dt_obj is not None:
            ws_anom.cell(r_idx, 2).number_format = DATE_FMT
        for c_idx in (4, 5, 6):
            if ws_anom.cell(r_idx, c_idx).value is not None:
                ws_anom.cell(r_idx, c_idx).number_format = MONEY_FMT

    a_end = max(2, ws_anom.max_row)
    ws_anom.auto_filter.ref = f"A1:J{a_end}"
    _autofit_columns(ws_anom)

    # Arkusz 1: Podsumowanie
    ws_sum.views.sheetView[0].showGridLines = True
    ws_sum["A1"] = f"Raport zakupowy: {date_start.isoformat()} – {date_end.isoformat()}"
    ws_sum["A1"].font = _TITLE_FONT

    ws_sum["A3"] = "Podsumowanie ogólne (KPI)"
    ws_sum["A3"].font = _SECTION_FONT

    has_par = len(included) > 0
    has_poz = any(len(r.pozycje) > 0 for r in included)

    kpi_rows = [
        ("Łączna suma wydatków", f"=SUM(Paragony!F2:F{p_end})" if has_par else 0.0, MONEY_FMT),
        ("Liczba paragonów w analizie", f"=COUNTA(Paragony!A2:A{p_end})" if has_par else 0, "0"),
        ("Średni koszyk", "=IFERROR(B4/B5,0)", MONEY_FMT),
        ("Łączne rabaty", f"=SUM(Paragony!G2:G{p_end})" if has_par else 0.0, MONEY_FMT),
        ("Liczba pozycji produktowych", f"=COUNTA(Pozycje!A2:A{i_end})" if has_poz else 0, "0"),
    ]
    for offset, (label, formula, num_fmt) in enumerate(kpi_rows, start=4):
        c_lbl = ws_sum.cell(offset, 1, label)
        c_val = ws_sum.cell(offset, 2, formula)
        c_lbl.font = _BOLD_FONT
        c_val.font = _BOLD_FONT
        c_val.number_format = num_fmt
        c_lbl.border = _THIN_BORDER
        c_val.border = _THIN_BORDER

    # Tabela 1: Wydatki miesięczne
    months = list_months_in_range(date_start, date_end)
    if not months:
        months = [(date_start.strftime("%Y-%m"), date_start.strftime("%Y-%m"))]

    m_title_row = 10
    ws_sum.cell(m_title_row, 1, "Wydatki miesięczne").font = _SECTION_FONT
    m_hdr_row = m_title_row + 1
    m_headers = ["Miesiąc", "Kod miesiąca", "Liczba paragonów", "Suma (PLN)", "Średni koszyk", "Udział %"]
    for idx, h in enumerate(m_headers, start=1):
        ws_sum.cell(m_hdr_row, idx, h)
    _style_header_row(ws_sum, m_hdr_row, len(m_headers), fill=_SUBHEADER_FILL)

    m_start = m_hdr_row + 1
    m_total_row = m_start + len(months)
    for i, (m_code, m_name) in enumerate(months):
        r = m_start + i
        ws_sum.cell(r, 1, m_name).border = _THIN_BORDER
        ws_sum.cell(r, 2, m_code).border = _THIN_BORDER
        c_cnt = ws_sum.cell(r, 3, f"=COUNTIF(Paragony!$C$2:$C${p_end}, B{r})" if has_par else 0)
        c_sum = ws_sum.cell(r, 4, f"=SUMIF(Paragony!$C$2:$C${p_end}, B{r}, Paragony!$F$2:$F${p_end})" if has_par else 0.0)
        c_avg = ws_sum.cell(r, 5, f"=IFERROR(D{r}/C{r},0)")
        c_pct = ws_sum.cell(r, 6, f"=IFERROR(D{r}/$D${m_total_row},0)")
        c_cnt.number_format = "0"
        c_sum.number_format = MONEY_FMT
        c_avg.number_format = MONEY_FMT
        c_pct.number_format = PCT_FMT
        for cell in (c_cnt, c_sum, c_avg, c_pct):
            cell.border = _THIN_BORDER

    m_end = m_total_row - 1
    ws_sum.cell(m_total_row, 1, "Razem")
    ws_sum.cell(m_total_row, 2, "")
    ws_sum.cell(m_total_row, 3, f"=SUM(C{m_start}:C{m_end})").number_format = "0"
    ws_sum.cell(m_total_row, 4, f"=SUM(D{m_start}:D{m_end})").number_format = MONEY_FMT
    ws_sum.cell(m_total_row, 5, f"=IFERROR(D{m_total_row}/C{m_total_row},0)").number_format = MONEY_FMT
    ws_sum.cell(m_total_row, 6, f"=SUM(F{m_start}:F{m_end})").number_format = PCT_FMT
    for c_idx in range(1, 7):
        cell = ws_sum.cell(m_total_row, c_idx)
        cell.font = _BOLD_FONT
        cell.fill = _TOTAL_FILL
        cell.border = _THIN_BORDER

    # Tabela 2: Wydatki wg kategorii
    c_title_row = m_total_row + 2
    ws_sum.cell(c_title_row, 1, "Wydatki wg kategorii").font = _SECTION_FONT
    c_hdr_row = c_title_row + 1
    c_headers = ["Kategoria", "Kod kategorii", "Liczba pozycji", "Kwota (PLN)", "Udział %"]
    for idx, h in enumerate(c_headers, start=1):
        ws_sum.cell(c_hdr_row, idx, h)
    _style_header_row(ws_sum, c_hdr_row, len(c_headers), fill=_SUBHEADER_FILL)

    cat_sums_py: dict[str, Decimal] = {c: Decimal("0.00") for c in ALLOWED_CATEGORIES}
    for rec in included:
        for item in rec.pozycje:
            cat = item.kategoria if item.kategoria in cat_sums_py else "inne"
            cat_sums_py[cat] += item.wartosc_koncowa
    sorted_cats = sorted(ALLOWED_CATEGORIES, key=lambda c: (-cat_sums_py[c], c))

    c_start = c_hdr_row + 1
    c_total_row = c_start + len(sorted_cats)
    for i, cat_code in enumerate(sorted_cats):
        r = c_start + i
        ws_sum.cell(r, 1, CATEGORY_LABELS.get(cat_code, cat_code)).border = _THIN_BORDER
        ws_sum.cell(r, 2, cat_code).border = _THIN_BORDER
        c_cnt = ws_sum.cell(r, 3, f"=COUNTIF(Pozycje!$F$2:$F${i_end}, B{r})" if has_poz else 0)
        c_sum = ws_sum.cell(r, 4, f"=SUMIF(Pozycje!$F$2:$F${i_end}, B{r}, Pozycje!$J$2:$J${i_end})" if has_poz else 0.0)
        c_pct = ws_sum.cell(r, 5, f"=IFERROR(D{r}/$D${c_total_row},0)")
        c_cnt.number_format = "0"
        c_sum.number_format = MONEY_FMT
        c_pct.number_format = PCT_FMT
        for cell in (c_cnt, c_sum, c_pct):
            cell.border = _THIN_BORDER

    c_end = c_total_row - 1
    ws_sum.cell(c_total_row, 1, "Razem")
    ws_sum.cell(c_total_row, 2, "")
    ws_sum.cell(c_total_row, 3, f"=SUM(C{c_start}:C{c_end})").number_format = "0"
    ws_sum.cell(c_total_row, 4, f"=SUM(D{c_start}:D{c_end})").number_format = MONEY_FMT
    ws_sum.cell(c_total_row, 5, f"=SUM(E{c_start}:E{c_end})").number_format = PCT_FMT
    for c_idx in range(1, 6):
        cell = ws_sum.cell(c_total_row, c_idx)
        cell.font = _BOLD_FONT
        cell.fill = _TOTAL_FILL
        cell.border = _THIN_BORDER

    # Tabela 3: TOP 10 sklepów
    s_title_row = c_total_row + 2
    ws_sum.cell(s_title_row, 1, "TOP 10 sklepów wg wydatków").font = _SECTION_FONT
    s_hdr_row = s_title_row + 1
    s_headers = ["Sklep", "Wizyty", "Suma (PLN)", "Średni paragon", "Udział %"]
    for idx, h in enumerate(s_headers, start=1):
        ws_sum.cell(s_hdr_row, idx, h)
    _style_header_row(ws_sum, s_hdr_row, len(s_headers), fill=_SUBHEADER_FILL)

    store_sums_py: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for rec in included:
        store_sums_py[rec.sklep] += receipt_effective_total(rec)
    top_stores = [s for s, _ in sorted(store_sums_py.items(), key=lambda x: (-x[1], x[0]))[:10]]
    if not top_stores:
        top_stores = ["Brak danych"]

    s_start = s_hdr_row + 1
    for i, store_name in enumerate(top_stores):
        r = s_start + i
        ws_sum.cell(r, 1, store_name).border = _THIN_BORDER
        c_cnt = ws_sum.cell(r, 2, f"=COUNTIF(Paragony!$D$2:$D${p_end}, A{r})" if has_par else 0)
        c_sum = ws_sum.cell(r, 3, f"=SUMIF(Paragony!$D$2:$D${p_end}, A{r}, Paragony!$F$2:$F${p_end})" if has_par else 0.0)
        c_avg = ws_sum.cell(r, 4, f"=IFERROR(C{r}/B{r},0)")
        c_pct = ws_sum.cell(r, 5, f"=IFERROR(C{r}/$B$4,0)")
        c_cnt.number_format = "0"
        c_sum.number_format = MONEY_FMT
        c_avg.number_format = MONEY_FMT
        c_pct.number_format = PCT_FMT
        for cell in (c_cnt, c_sum, c_avg, c_pct):
            cell.border = _THIN_BORDER
    s_end = s_start + len(top_stores) - 1

    # Tabela 4: TOP 10 produktów
    pr_title_row = s_end + 2
    ws_sum.cell(pr_title_row, 1, "TOP 10 produktów wg wydatków (po normalizacji nazw)").font = _SECTION_FONT
    pr_hdr_row = pr_title_row + 1
    pr_headers = ["Produkt", "Wystąpienia", "Łączna ilość", "Łączna kwota (PLN)", "Średnia cena"]
    for idx, h in enumerate(pr_headers, start=1):
        ws_sum.cell(pr_hdr_row, idx, h)
    _style_header_row(ws_sum, pr_hdr_row, len(pr_headers), fill=_SUBHEADER_FILL)

    prod_sums_py: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    prod_disp_py: dict[str, Counter[str]] = defaultdict(Counter)
    for rec in included:
        for item in rec.pozycje:
            k, d = normalize_product_name(item.nazwa_produktu)
            prod_sums_py[k] += item.wartosc_koncowa
            prod_disp_py[k][d] += 1
    top_prods = [
        prod_disp_py[k].most_common(1)[0][0]
        for k, _ in sorted(prod_sums_py.items(), key=lambda x: (-x[1], x[0]))[:10]
    ]
    if not top_prods:
        top_prods = ["Brak danych"]

    pr_start = pr_hdr_row + 1
    for i, prod_name in enumerate(top_prods):
        r = pr_start + i
        ws_sum.cell(r, 1, prod_name).border = _THIN_BORDER
        c_cnt = ws_sum.cell(r, 2, f"=COUNTIF(Pozycje!$E$2:$E${i_end}, A{r})" if has_poz else 0)
        c_qty = ws_sum.cell(r, 3, f"=SUMIF(Pozycje!$E$2:$E${i_end}, A{r}, Pozycje!$G$2:$G${i_end})" if has_poz else 0.0)
        c_sum = ws_sum.cell(r, 4, f"=SUMIF(Pozycje!$E$2:$E${i_end}, A{r}, Pozycje!$J$2:$J${i_end})" if has_poz else 0.0)
        c_avg = ws_sum.cell(r, 5, f"=IFERROR(D{r}/B{r},0)")
        c_cnt.number_format = "0"
        c_qty.number_format = QTY_FMT
        c_sum.number_format = MONEY_FMT
        c_avg.number_format = MONEY_FMT
        for cell in (c_cnt, c_qty, c_sum, c_avg):
            cell.border = _THIN_BORDER

    col_widths = {1: 34, 2: 20, 3: 18, 4: 18, 5: 16, 6: 14}
    for col_i, width in col_widths.items():
        ws_sum.column_dimensions[get_column_letter(col_i)].width = width

    chart_m = BarChart()
    chart_m.type = "col"
    chart_m.style = 10
    chart_m.title = "Wydatki miesięczne"
    chart_m.y_axis.title = "PLN"
    chart_m.legend = None
    data_m = Reference(ws_sum, min_col=4, min_row=m_hdr_row, max_row=m_end)
    cats_m = Reference(ws_sum, min_col=1, min_row=m_start, max_row=m_end)
    chart_m.add_data(data_m, titles_from_data=True)
    chart_m.set_categories(cats_m)
    chart_m.width = 16
    chart_m.height = 9
    ws_sum.add_chart(chart_m, "H3")

    chart_c = BarChart()
    chart_c.type = "bar"
    chart_c.style = 11
    chart_c.title = "Wydatki wg kategorii (PLN)"
    chart_c.x_axis.title = "PLN"
    chart_c.legend = None
    data_c = Reference(ws_sum, min_col=4, min_row=c_hdr_row, max_row=c_end)
    cats_c = Reference(ws_sum, min_col=1, min_row=c_start, max_row=c_end)
    chart_c.add_data(data_c, titles_from_data=True)
    chart_c.set_categories(cats_c)
    chart_c.width = 16
    chart_c.height = 11
    ws_sum.add_chart(chart_c, "H20")

    chart_s = BarChart()
    chart_s.type = "bar"
    chart_s.style = 12
    chart_s.title = "TOP 10 sklepów wg wydatków (PLN)"
    chart_s.x_axis.title = "PLN"
    chart_s.legend = None
    data_s = Reference(ws_sum, min_col=3, min_row=s_hdr_row, max_row=s_end)
    cats_s = Reference(ws_sum, min_col=1, min_row=s_start, max_row=s_end)
    chart_s.add_data(data_s, titles_from_data=True)
    chart_s.set_categories(cats_s)
    chart_s.width = 16
    chart_s.height = 11
    ws_sum.add_chart(chart_s, "H41")

    wb.save(xlsx_path)
    return xlsx_path
