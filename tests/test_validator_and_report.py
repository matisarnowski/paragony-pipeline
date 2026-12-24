"""Testy jednostkowe walidacji Decimal, rabatów, cache SHA-256, eksportu CSV i raportu MD."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from src.charts import generate_charts
from src.config import Settings
from src.excel_exporter import export_excel
from src.exporter import export_csvs
from src.extractor import DailyQuotaExhaustedError, ReceiptExtractor
from src.normalize import clean_product_name, normalize_store, refine_category
from src.report import generate_markdown_report
from src.schemas import ExtractedItem, ExtractedReceipt
from src.validator import flag_potential_duplicates, validate_receipt


def test_normalize_store_variants() -> None:
    assert normalize_store("Jeronimo Martins Polska S.A.") == "Biedronka"
    assert normalize_store("BIEDRONKA 1234") == "Biedronka"
    assert normalize_store("Lidl sp. z o.o. sp. k.") == "Lidl"
    assert normalize_store("Żabka Polska Sp. z o.o.") == "Żabka"
    assert normalize_store("Zabka") == "Żabka"
    assert normalize_store("NETTO Sp. z o.o.") == "Netto"
    assert normalize_store("  ") == "Nieznany"


def test_biedronka_lidl_discount_handling_no_double_subtraction() -> None:
    # Scenariusz 1: model poprawnie wpisał wartosc_koncowa PO rabacie
    raw_ok = ExtractedReceipt(
        data="2026-10-15",
        sklep="Lidl sp. z o.o.",
        pozycje=[
            ExtractedItem(
                nazwa_produktu="Masło Ekstra 200g",
                kategoria="nabial_jaja",
                ilosc=2.0,
                cena_jednostkowa=7.99,
                rabat=4.00,
                wartosc_koncowa=11.98,
            ),
            ExtractedItem(
                nazwa_produktu="Chleb wiejski",
                kategoria="pieczywo_sypkie",
                ilosc=1.0,
                cena_jednostkowa=4.50,
                rabat=0.0,
                wartosc_koncowa=4.50,
            ),
        ],
        suma_pln=16.48,
        czytelny=True,
        uwagi="",
    )
    rec_ok = validate_receipt(raw_ok, "lidl1.jpg", "h1", z_cache=False)
    assert rec_ok.status_walidacji == "OK"
    assert rec_ok.suma_pozycji_pln == Decimal("16.48")
    assert rec_ok.rabaty_lacznie == Decimal("4.00")
    assert rec_ok.roznica_pln == Decimal("0.00")

    # Scenariusz 2: model wpisał w wartosc_koncowa kwotę brutto mimo dodatniego rabatu (częste w Biedronce)
    raw_gross = ExtractedReceipt(
        data="2026-10-16",
        sklep="Jeronimo Martins Polska",
        pozycje=[
            ExtractedItem(
                nazwa_produktu="Kawa ziarnista",
                kategoria="napoje_kawa_herbata",
                ilosc=1.0,
                cena_jednostkowa=39.99,
                rabat=-10.00,  # ujemny znak rabatu powinien być znormalizowany
                wartosc_koncowa=39.99,
            )
        ],
        suma_pln=29.99,
        czytelny=True,
        uwagi="",
    )
    rec_gross = validate_receipt(raw_gross, "biedra1.jpg", "h2", z_cache=False)
    assert rec_gross.status_walidacji == "OK"
    assert rec_gross.pozycje[0].rabat == Decimal("10.00")
    assert rec_gross.pozycje[0].wartosc_koncowa == Decimal("29.99")
    assert rec_gross.suma_pozycji_pln == Decimal("29.99")

    # Scenariusz 3: osierocona linia rabatowa OPUST -2.50
    raw_orphan = ExtractedReceipt(
        data="2026-10-17",
        sklep="Biedronka",
        pozycje=[
            ExtractedItem(
                nazwa_produktu="Jabłka 1kg",
                kategoria="owoce_warzywa",
                ilosc=1.0,
                cena_jednostkowa=5.00,
                rabat=0.0,
                wartosc_koncowa=5.00,
            ),
            ExtractedItem(
                nazwa_produktu="OPUST",
                kategoria="inne",
                ilosc=1.0,
                cena_jednostkowa=-2.50,
                rabat=0.0,
                wartosc_koncowa=-2.50,
            ),
        ],
        suma_pln=2.50,
        czytelny=True,
        uwagi="",
    )
    rec_orphan = validate_receipt(raw_orphan, "biedra_opust.jpg", "h3", z_cache=False)
    assert rec_orphan.status_walidacji == "OK"
    assert len(rec_orphan.pozycje) == 1
    assert rec_orphan.suma_pozycji_pln == Decimal("2.50")
    assert rec_orphan.rabaty_lacznie == Decimal("2.50")


def test_tolerance_boundary_0_05_pln() -> None:
    # Różnica dokładnie 0.05 -> OK
    raw_edge_ok = ExtractedReceipt(
        data="2026-11-01",
        sklep="Netto",
        pozycje=[
            ExtractedItem(
                nazwa_produktu="Mleko",
                kategoria="nabial_jaja",
                ilosc=1.0,
                cena_jednostkowa=3.50,
                rabat=0.0,
                wartosc_koncowa=3.50,
            )
        ],
        suma_pln=3.55,
        czytelny=True,
    )
    res_ok = validate_receipt(raw_edge_ok, "netto_ok.jpg", "h4", z_cache=False)
    assert res_ok.roznica_pln == Decimal("-0.05")
    assert res_ok.do_sprawdzenia is False
    assert res_ok.status_walidacji == "OK"

    # Różnica 0.06 -> DO_SPRAWDZENIA
    raw_edge_fail = ExtractedReceipt(
        data="2026-11-01",
        sklep="Netto",
        pozycje=[
            ExtractedItem(
                nazwa_produktu="Mleko",
                kategoria="nabial_jaja",
                ilosc=1.0,
                cena_jednostkowa=3.50,
                rabat=0.0,
                wartosc_koncowa=3.50,
            )
        ],
        suma_pln=3.56,
        czytelny=True,
    )
    res_fail = validate_receipt(raw_edge_fail, "netto_fail.jpg", "h5", z_cache=False)
    assert res_fail.roznica_pln == Decimal("-0.06")
    assert res_fail.do_sprawdzenia is True
    assert any("ROZBIEZNOSC_SUMY" in r for r in res_fail.powod_sprawdzenia)


def test_unreadable_and_duplicate_detection_and_exports(tmp_path: Path) -> None:
    r1 = validate_receipt(
        ExtractedReceipt(
            data="2026-10-15",
            sklep="Żabka",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="Hot-dog",
                    kategoria="przekaski",
                    ilosc=1.0,
                    cena_jednostkowa=9.99,
                    rabat=0.0,
                    wartosc_koncowa=9.99,
                ),
                ExtractedItem(
                    nazwa_produktu="Kawa czarna",
                    kategoria="napoje_kawa_herbata",
                    ilosc=1.0,
                    cena_jednostkowa=8.00,
                    rabat=0.0,
                    wartosc_koncowa=8.00,
                ),
            ],
            suma_pln=17.99,
            czytelny=True,
        ),
        "zabka_1.jpg",
        "ha",
        z_cache=False,
    )
    r2_dup = validate_receipt(
        ExtractedReceipt(
            data="2026-10-15",
            sklep="Żabka",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="Hot-dog",
                    kategoria="przekaski",
                    ilosc=1.0,
                    cena_jednostkowa=9.99,
                    rabat=0.0,
                    wartosc_koncowa=9.99,
                ),
                ExtractedItem(
                    nazwa_produktu="Kawa czarna",
                    kategoria="napoje_kawa_herbata",
                    ilosc=1.0,
                    cena_jednostkowa=8.00,
                    rabat=0.0,
                    wartosc_koncowa=8.00,
                ),
            ],
            suma_pln=17.99,
            czytelny=True,
        ),
        "zabka_1(1).jpg",
        "hb",
        z_cache=False,
    )
    r3_unreadable = validate_receipt(
        ExtractedReceipt(
            data=None,
            sklep="Lidl",
            pozycje=[],
            suma_pln=None,
            czytelny=False,
            uwagi="Paragon całkowicie rozmazany",
        ),
        "blurry.jpg",
        "hc",
        z_cache=False,
    )

    receipts = [r1, r2_dup, r3_unreadable]
    flag_potential_duplicates(receipts)
    assert r1.do_sprawdzenia is False
    assert r2_dup.do_sprawdzenia is True
    assert any("POTENCJALNY_DUPLIKAT" in r for r in r2_dup.powod_sprawdzenia)
    assert r3_unreadable.do_sprawdzenia is True

    out_dir = tmp_path / "output"
    paths = export_csvs(receipts, out_dir)

    with paths["do_sprawdzenia"].open("r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    flagged_names = {row["nazwa_pliku"] for row in rows}
    assert flagged_names == {"zabka_1(1).jpg", "blurry.jpg"}

    report_path = generate_markdown_report(receipts, out_dir)
    md = report_path.read_text(encoding="utf-8")
    assert "## 1. Podsumowanie ogólne" in md
    assert "## 2. Tabela wydatków wg sklepów" in md
    assert "## 3. Tabela wydatków wg kategorii" in md
    assert "## 4. Top 10 najczęściej kupowanych produktów i największych pozycji kosztowych" in md
    assert "## 5. Sekcja anomalii" in md
    assert "## 6. 3 konkretne wnioski oszczędnościowe" in md
    assert "17.99 PLN" in md
    assert "Żabka" in md


def test_cache_prevents_second_api_call(tmp_path: Path) -> None:
    input_dir = tmp_path / "paragony"
    cache_dir = tmp_path / "cache"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    sample_file = input_dir / "test.png"
    # Minimalny poprawny nagłówek PNG 1x1 px
    sample_file.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
        b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    api_calls = {"count": 0}
    fake_receipt = ExtractedReceipt(
        data="2026-11-10",
        sklep="Żabka",
        pozycje=[
            ExtractedItem(
                nazwa_produktu="Woda niegazowana",
                kategoria="napoje_kawa_herbata",
                ilosc=1.0,
                cena_jednostkowa=2.99,
                rabat=0.0,
                wartosc_koncowa=2.99,
            )
        ],
        suma_pln=2.99,
        czytelny=True,
    )

    class FakeModels:
        def generate_content(self, **kwargs):  # type: ignore[no-untyped-def]
            api_calls["count"] += 1
            return SimpleNamespace(parsed=fake_receipt, text=None)

    fake_client = SimpleNamespace(models=FakeModels())
    settings = Settings(
        base_dir=tmp_path,
        input_dir=input_dir,
        cache_dir=cache_dir,
        output_dir=output_dir,
        gemini_api_key="dummy-key",
        gemini_model="gemini-3.5-flash-lite",
        api_delay_seconds=0.0,
    )

    extractor = ReceiptExtractor(settings, client_factory=lambda: fake_client)
    res1 = extractor.extract(sample_file)
    res2 = extractor.extract(sample_file)

    assert api_calls["count"] == 1
    assert res1.from_cache is False
    assert res2.from_cache is True
    assert res2.receipt.sklep == "Żabka"


def test_daily_quota_error_does_not_retry(tmp_path: Path) -> None:
    input_dir = tmp_path / "paragony"
    cache_dir = tmp_path / "cache"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    sample_file = input_dir / "quota.png"
    sample_file.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
        b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    api_calls = {"count": 0}

    class FakeModels:
        def generate_content(self, **kwargs):  # type: ignore[no-untyped-def]
            api_calls["count"] += 1
            raise RuntimeError("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier")

    settings = Settings(
        base_dir=tmp_path,
        input_dir=input_dir,
        cache_dir=cache_dir,
        output_dir=output_dir,
        gemini_api_key="dummy-key",
        gemini_model="gemini-3.5-flash-lite",
        api_delay_seconds=0.0,
    )
    extractor = ReceiptExtractor(settings, client_factory=lambda: SimpleNamespace(models=FakeModels()))
    with pytest.raises(DailyQuotaExhaustedError):
        extractor.extract(sample_file)
    assert api_calls["count"] == 1


def test_prefix_cleaning_and_category_refinement() -> None:
    assert clean_product_name("C_BANANY LUZ") == "BANANY LUZ"
    assert clean_product_name("A_KAWA MK PREMI. 1KG") == "KAWA MK PREMI. 1KG"
    assert clean_product_name("B.TOFU WĘDZONE 180 G") == "TOFU WĘDZONE 180 G"
    assert clean_product_name("S. PUSZ. MIX 150 G") == "S. PUSZ. MIX 150 G"

    assert refine_category("Pizzeria Bella", "PIZZA", "inne") == "gastronomia"
    assert refine_category("Salon Podologiczny", "Podologia", "inne") == "zdrowie_uslugi"
    assert refine_category("Apteka Zdrowie", "Lek Ryczałtowy B", "inne") == "apteka_leki"
    assert refine_category("Kwiaciarnia Róża", "BUKIETY OKOLICZ K.", "inne") == "odziez_dom_prezenty"
    assert refine_category("Empik", "Książka Powieść", "inne") == "kultura_rozrywka"


def test_pharmacy_nfz_date_sanity_out_of_range_charts_and_excel(tmp_path: Path) -> None:
    # 1. Apteka z lekiem refundowanym na 0.00 i DO ZAPŁATY 49.46
    r_apteka = validate_receipt(
        ExtractedReceipt(
            data="2026-11-21",
            sklep="Apteka Zdrowie",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="Lek Refundowany A",
                    kategoria="apteka_leki",
                    ilosc=1.0,
                    cena_jednostkowa=0.00,
                    rabat=0.0,
                    wartosc_koncowa=0.00,
                ),
                ExtractedItem(
                    nazwa_produktu="Lek Ryczałtowy B",
                    kategoria="apteka_leki",
                    ilosc=1.0,
                    cena_jednostkowa=49.46,
                    rabat=0.0,
                    wartosc_koncowa=49.46,
                ),
            ],
            suma_pln=49.46,
            czytelny=True,
        ),
        "PXL_20261121_120000.jpg",
        "h_apt",
        z_cache=False,
    )
    assert r_apteka.status_walidacji == "OK"
    assert r_apteka.pozycje[0].wartosc_koncowa == Decimal("0.00")
    assert r_apteka.pozycje[0].kategoria == "apteka_leki"

    # 2. Kwiaciarnia z błędną zamianą MM/DD (2026-04-12 zamiast 2026-12-04) przy zdjęciu 2026-12-06
    r_kwiaciarnia = validate_receipt(
        ExtractedReceipt(
            data="2026-04-12",
            sklep="Kwiaciarnia Róża",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="BUKIETY OKOLICZ K.",
                    kategoria="inne",
                    ilosc=1.0,
                    cena_jednostkowa=36.00,
                    rabat=0.0,
                    wartosc_koncowa=36.00,
                )
            ],
            suma_pln=36.00,
            czytelny=True,
        ),
        "PXL_20261206_120000.jpg",
        "h_kw",
        z_cache=False,
    )
    assert r_kwiaciarnia.data == "2026-12-04"
    assert r_kwiaciarnia.status_walidacji == "OK"
    assert r_kwiaciarnia.pozycje[0].kategoria == "odziez_dom_prezenty"

    # 3. Paragon spoza zakresu (wrzesień) - ma być wykluczony z głównych statystyk
    r_sept = validate_receipt(
        ExtractedReceipt(
            data="2026-09-22",
            sklep="Gabinet Stomatologiczny Uśmiech",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="USUN.KAMIEN",
                    kategoria="inne",
                    ilosc=1.0,
                    cena_jednostkowa=450.00,
                    rabat=0.0,
                    wartosc_koncowa=450.00,
                )
            ],
            suma_pln=450.00,
            czytelny=True,
        ),
        "PXL_20261023_120000.jpg",
        "h_sep",
        z_cache=False,
    )
    assert any("DATA_POZA_ZAKRESEM" in x for x in r_sept.powod_sprawdzenia)

    # 4. Paragon spożywczy i gastronomiczny
    r_netto = validate_receipt(
        ExtractedReceipt(
            data="2026-10-10",
            sklep="Netto",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="C_BANANY LUZ",
                    kategoria="owoce_warzywa",
                    ilosc=2.0,
                    cena_jednostkowa=5.00,
                    rabat=0.0,
                    wartosc_koncowa=10.00,
                )
            ],
            suma_pln=10.00,
            czytelny=True,
        ),
        "PXL_20261010_100000000.jpg",
        "h_net",
        z_cache=False,
    )
    r_pizza = validate_receipt(
        ExtractedReceipt(
            data="2026-10-11",
            sklep="Pizzeria Bella",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="PIZZA",
                    kategoria="inne",
                    ilosc=1.0,
                    cena_jednostkowa=44.00,
                    rabat=0.0,
                    wartosc_koncowa=44.00,
                )
            ],
            suma_pln=44.00,
            czytelny=True,
        ),
        "PXL_20261011_100000000.jpg",
        "h_piz",
        z_cache=False,
    )

    receipts = [r_apteka, r_kwiaciarnia, r_sept, r_netto, r_pizza]
    flag_potential_duplicates(receipts)

    out_dir = tmp_path / "output"
    charts = generate_charts(receipts, out_dir)
    assert len(charts) == 4
    for p in charts.values():
        assert p.is_file() and p.stat().st_size > 10_000

    xlsx_path = export_excel(receipts, out_dir)
    wb = load_workbook(xlsx_path, data_only=False)
    assert wb.sheetnames == ["Podsumowanie", "Paragony", "Pozycje", "Anomalie_i_poza_zakresem"]
    ws_sum = wb["Podsumowanie"]
    assert ws_sum["B4"].value == "=SUM(Paragony!F2:F5)"
    assert ws_sum["B4"].number_format == '#,##0.00 "zł"'
    assert len(ws_sum._charts) == 3
    ws_par = wb["Paragony"]
    assert ws_par.max_row == 5  # 4 paragony w zakresie + nagłówek (wrzesień wykluczony!)
    assert isinstance(ws_par["F2"].value, float)
    ws_anom = wb["Anomalie_i_poza_zakresem"]
    assert ws_anom.max_row == 2  # tylko wrzesień

    md_path = generate_markdown_report(receipts, out_dir)
    md = md_path.read_text(encoding="utf-8")
    # Suma główna = 49.46 + 36.00 + 10.00 + 44.00 = 139.46 (bez 450.00 z września)
    assert "139.46 PLN" in md
    assert "wykresy/01_wydatki_miesieczne.png" in md
    assert "Żabka" not in md  # brak zasztywnionego wniosku o Żabce
    assert "Gastronomia" in md
    assert "Odzież, dom i prezenty" in md
    assert "Apteka i leki" not in md.split("## 6.")[1]  # koszty medyczne wyłączone z sekcji 6
