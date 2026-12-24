"""Generator raportu zakupowego Markdown z obliczeniami w decimal.Decimal."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .config import (
    ALLOWED_CATEGORIES,
    CATEGORY_LABELS,
    DATE_END,
    DATE_START,
    FIXED_OR_MEDICAL_CATEGORIES,
)
from .normalize import normalize_product_name
from .schemas import ValidatedReceipt
from .validator import (
    is_date_in_range,
    is_in_analysis_scope,
    is_potential_duplicate,
    list_months_in_range,
    receipt_effective_total,
)

ZERO = Decimal("0.00")
TWO_PLACES = Decimal("0.01")
HUNDRED = Decimal("100")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _pct(part: Decimal, total: Decimal) -> Decimal:
    if total <= ZERO:
        return ZERO
    return _q2((part / total) * HUNDRED)


def _avg(total: Decimal, count: int) -> Decimal:
    if count <= 0:
        return ZERO
    return _q2(total / Decimal(count))


@dataclass
class _ProductAgg:
    display_counts: Counter[str]
    category_counts: Counter[str]
    occurrences: int = 0
    total_qty: Decimal = Decimal("0")
    total_spend: Decimal = ZERO


def build_dynamic_savings_recommendations(
    included: list[ValidatedReceipt],
    cat_sums: dict[str, Decimal],
    cat_counts: dict[str, int],
    total_items_spend: Decimal,
) -> list[str]:
    """Generuje 3 konkretne rekomendacje oszczędnościowe wyłącznie na bazie TOP 3 obszarów pozamedycznych."""
    controllable_cats = [
        (cat, cat_sums[cat])
        for cat in ALLOWED_CATEGORIES
        if cat not in FIXED_OR_MEDICAL_CATEGORIES and cat_sums[cat] > ZERO
    ]
    controllable_cats.sort(key=lambda x: (-x[1], -cat_counts[x[0]], x[0]))
    top3 = controllable_cats[:3]

    if not top3:
        return ["Brak wystarczających danych pozamedycznych do wyznaczenia rekomendacji oszczędnościowych."]

    non_med_total = _q2(sum((val for _, val in controllable_cats), ZERO))

    cat_products: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    cat_prod_display: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    cat_stores: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    cat_store_visits: dict[str, set[str]] = defaultdict(set)

    for rec in included:
        for item in rec.pozycje:
            cat = item.kategoria if item.kategoria in cat_sums else "inne"
            key, disp = normalize_product_name(item.nazwa_produktu)
            cat_products[cat][key] = _q2(cat_products[cat][key] + item.wartosc_koncowa)
            cat_prod_display[cat][key][disp] += 1
            cat_stores[cat][rec.sklep] = _q2(cat_stores[cat][rec.sklep] + item.wartosc_koncowa)
            cat_store_visits[cat].add(rec.nazwa_pliku)

    action_by_cat: dict[str, tuple[Decimal, str]] = {
        "gastronomia": (
            Decimal("0.30"),
            "Ograniczenie zamówień z pizzerii/restauracji oraz dań na wagę o 30% (np. zamiana co trzeciego zamówienia na posiłek przygotowany w domu)",
        ),
        "nabial_jaja": (
            Decimal("0.15"),
            "Zakup podstawowych produktów nabiałowych (jaja, maślanka, sery) w wielopakach promocyjnych oraz porównywanie cen między dyskontami",
        ),
        "owoce_warzywa": (
            Decimal("0.15"),
            "Planowanie zakupów warzyw i owoców sezonowych pod tygodniowy jadłospis oraz unikanie przepłaconych paczkowanych porcji",
        ),
        "chemia_dom": (
            Decimal("0.20"),
            "Kupowanie środków czystości i artykułów higienicznych w dużych opakowaniach/promocjach 1+1 gratis zamiast pojedynczych sztuk",
        ),
        "przekaski": (
            Decimal("0.35"),
            "Ograniczenie impulsywnych słodyczy i przekąsek przy kasie o 35% poprzez zakupy z gotową listą",
        ),
        "napoje_kawa_herbata": (
            Decimal("0.25"),
            "Zmiana napojów butelkowanych na wodę filtrowaną i zakup kawy ziarnistej wyłącznie w promocjach gazetkowych",
        ),
        "pieczywo_sypkie": (
            Decimal("0.15"),
            "Ograniczenie marnowania pieczywa (mrożenie nadwyżek) i zakup produktów sypkich pod markami własnymi dyskontów",
        ),
        "odziez_dom_prezenty": (
            Decimal("0.25"),
            "Wyznaczenie osobnego miesięcznego limitu na zakupy dekoracyjne/prezentowe oraz korzystanie z wyprzedaży sezonowych",
        ),
        "kultura_rozrywka": (
            Decimal("0.20"),
            "Korzystanie z biblioteki/e-booków w abonamencie oraz dni z tańszymi biletami przed zakupem pojedynczych pozycji",
        ),
        "inne": (
            Decimal("0.15"),
            "Przejście na większe opakowania produktów roślinnych/gotowych i ograniczanie jednorazowych toreb zakupowych",
        ),
    }

    lines: list[str] = []
    for idx, (cat_code, cat_val) in enumerate(top3, start=1):
        label = CATEGORY_LABELS.get(cat_code, cat_code)
        pct_all = _pct(cat_val, total_items_spend)
        pct_non_med = _pct(cat_val, non_med_total)
        top_prods = sorted(cat_products[cat_code].items(), key=lambda x: (-x[1], x[0]))[:3]
        top_prod_str = ", ".join(
            f"{cat_prod_display[cat_code][k].most_common(1)[0][0]} ({v:.2f} PLN)"
            for k, v in top_prods
        )
        top_stores = sorted(cat_stores[cat_code].items(), key=lambda x: (-x[1], x[0]))[:2]
        top_store_str = ", ".join(f"{s} ({v:.2f} PLN)" for s, v in top_stores)

        cut_rate, advice = action_by_cat.get(
            cat_code,
            (Decimal("0.15"), "Optymalizacja zakupów w tej kategorii poprzez planowanie z listą i wykorzystanie promocji"),
        )
        cut_pct_int = int((cut_rate * HUNDRED).to_integral_value())
        est_savings = _q2(cat_val * cut_rate)

        lines.append(
            f"{idx}. **{label} (`{cat_code}`) — {cat_val:.2f} PLN "
            f"({pct_all:.2f}% wszystkich wydatków, {pct_non_med:.2f}% wydatków pozamedycznych):**"
        )
        lines.append(
            f"   - Kategoria obejmuje **{cat_counts[cat_code]}** pozycji na **{len(cat_store_visits[cat_code])}** paragonach. "
            f"Główne pozycje kosztowe: {top_prod_str}; główne miejsca zakupu: {top_store_str}."
        )
        lines.append(
            f"   - **Rekomendacja:** {advice} — redukcja tej kategorii o **{cut_pct_int}%** daje **{est_savings:.2f} PLN** oszczędności w analizowanym okresie."
        )
        lines.append("")

    return lines


def generate_markdown_report(
    receipts: list[ValidatedReceipt],
    output_dir: Path,
    *,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
    embed_png_charts: bool = True,
) -> Path:
    """Tworzy plik raport_zakupy_2026_10_12.md z pełną analizą dla zadanego zakresu dat."""
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "raport_zakupy_2026_10_12.md"

    total_files = len(receipts)
    flagged = [r for r in receipts if r.do_sprawdzenia]
    duplicate_receipts = [r for r in receipts if is_potential_duplicate(r)]
    out_of_range_receipts = [
        r for r in receipts if not is_potential_duplicate(r) and not is_date_in_range(r, date_start=date_start, date_end=date_end)
    ]
    unreadable_receipts = [r for r in receipts if not r.czytelny]

    included: list[ValidatedReceipt] = [
        r for r in receipts if is_in_analysis_scope(r, date_start=date_start, date_end=date_end)
    ]

    included_count = len(included)
    total_spend = _q2(sum((receipt_effective_total(r) for r in included), ZERO))
    total_discounts = _q2(sum((r.rabaty_lacznie for r in included), ZERO))
    avg_basket = _avg(total_spend, included_count)

    month_defs = list_months_in_range(date_start, date_end)
    month_stats: dict[str, list[ValidatedReceipt]] = defaultdict(list)
    for rec in included:
        if rec.data and len(rec.data) >= 7:
            month_stats[rec.data[:7]].append(rec)

    store_groups: dict[str, list[ValidatedReceipt]] = defaultdict(list)
    for rec in included:
        store_groups[rec.sklep].append(rec)

    store_rows = []
    for store, recs in store_groups.items():
        s_sum = _q2(sum((receipt_effective_total(r) for r in recs), ZERO))
        store_rows.append((store, len(recs), s_sum, _avg(s_sum, len(recs)), _pct(s_sum, total_spend)))
    store_rows.sort(key=lambda x: (-x[2], -x[1], x[0]))

    cat_counts: dict[str, int] = {cat: 0 for cat in ALLOWED_CATEGORIES}
    cat_sums: dict[str, Decimal] = {cat: ZERO for cat in ALLOWED_CATEGORIES}
    product_aggs: dict[str, _ProductAgg] = {}
    single_items: list[tuple[str, str, str, Decimal]] = []

    for rec in included:
        for item in rec.pozycje:
            cat = item.kategoria if item.kategoria in cat_sums else "inne"
            cat_counts[cat] += 1
            cat_sums[cat] = _q2(cat_sums[cat] + item.wartosc_koncowa)

            key, display = normalize_product_name(item.nazwa_produktu)
            if key not in product_aggs:
                product_aggs[key] = _ProductAgg(display_counts=Counter(), category_counts=Counter())
            agg = product_aggs[key]
            agg.display_counts[display] += 1
            agg.category_counts[cat] += 1
            agg.occurrences += 1
            agg.total_qty += item.ilosc
            agg.total_spend = _q2(agg.total_spend + item.wartosc_koncowa)

            single_items.append((display, rec.sklep, rec.data or "-", item.wartosc_koncowa))

    total_items_spend = _q2(sum(cat_sums.values(), ZERO))
    cat_rows = []
    for cat in ALLOWED_CATEGORIES:
        c_sum = cat_sums[cat]
        cat_rows.append((cat, CATEGORY_LABELS.get(cat, cat), cat_counts[cat], c_sum, _pct(c_sum, total_items_spend)))
    cat_rows.sort(key=lambda x: (-x[3], -x[2], x[0]))

    top_frequent = sorted(
        product_aggs.values(),
        key=lambda a: (-a.occurrences, -a.total_spend, a.display_counts.most_common(1)[0][0]),
    )[:10]

    top_cost_products = sorted(
        product_aggs.values(),
        key=lambda a: (-a.total_spend, -a.occurrences, a.display_counts.most_common(1)[0][0]),
    )[:10]

    top_single_items = sorted(single_items, key=lambda x: (-x[3], x[0]))[:10]

    gross_before_discounts = _q2(total_spend + total_discounts)
    discount_rate = _pct(total_discounts, gross_before_discounts)

    lines: list[str] = [
        f"# Raport zakupowy: {date_start.isoformat()} – {date_end.isoformat()}",
        "",
        "> **Metodologia:** Przetworzono łącznie **"
        f"{total_files}** plików. Do głównych statystyk, wykresów i arkuszy `Paragony`/`Pozycje` (sekcje 1–4 i 6) włączono wyłącznie **{included_count}** "
        f"unikalnych paragonów z okresu `{date_start.isoformat()}` – `{date_end.isoformat()}` (wykluczono **{len(duplicate_receipts)}** potencjalnych duplikatów "
        f"oraz **{len(out_of_range_receipts)}** unikalnych paragonów spoza zakresu dat). Dla aptek uwzględniono wyłącznie rzeczywistą odpłatność pacjenta po refundacji NFZ. "
        "Wszystkie anomalie oraz paragony spoza okresu zestawiono w sekcji 5, w `output/do_sprawdzenia.csv` oraz w arkuszu `Anomalie_i_poza_zakresem` pliku Excel.",
        "",
        "## 1. Podsumowanie ogólne",
        "",
        f"- **Łączna suma wydatków ({date_start.isoformat()} – {date_end.isoformat()}):** {total_spend:.2f} PLN",
        f"- **Liczba paragonów w analizie:** {included_count} (wszystkich plików: {total_files}, w `do_sprawdzenia.csv`: {len(flagged)})",
        f"- **Średni koszyk:** {avg_basket:.2f} PLN",
        f"- **Łączna suma odczytanych rabatów sklepowych:** {total_discounts:.2f} PLN ({discount_rate:.2f}% wartości brutto przed rabatami)",
        "",
        "### Podział na miesiące",
        "",
        "| Miesiąc | Liczba paragonów | Suma (PLN) | Średni koszyk (PLN) | % całości |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]

    for ym_code, m_label in month_defs:
        recs = month_stats.get(ym_code, [])
        m_sum = _q2(sum((receipt_effective_total(r) for r in recs), ZERO))
        m_avg = _avg(m_sum, len(recs))
        m_pct = _pct(m_sum, total_spend)
        lines.append(f"| {m_label} | {len(recs)} | {m_sum:.2f} | {m_avg:.2f} | {m_pct:.2f}% |")

    if embed_png_charts:
        lines.extend(["", "![Wydatki miesięczne](wykresy/01_wydatki_miesieczne.png)"])

    lines.extend([
        "",
        "## 2. Tabela wydatków wg sklepów",
        "",
        "| Sklep | Wizyty | Suma (PLN) | Średni paragon (PLN) | % całości |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    if store_rows:
        for store, visits, s_sum, s_avg, s_pct in store_rows:
            lines.append(f"| {store} | {visits} | {s_sum:.2f} | {s_avg:.2f} | {s_pct:.2f}% |")
    else:
        lines.append("| Brak danych | 0 | 0.00 | 0.00 | 0.00% |")

    if embed_png_charts:
        lines.extend(["", "![TOP 10 sklepów wg wydatków](wykresy/03_top10_sklepy.png)"])

    lines.extend([
        "",
        "## 3. Tabela wydatków wg kategorii",
        "",
        f"_Suma wartości pozycji w kategoriach: **{total_items_spend:.2f} PLN**._",
        "",
        "| Kategoria | Kod | Liczba pozycji | Kwota (PLN) | % całości |",
        "| --- | --- | ---: | ---: | ---: |",
    ])
    for cat_code, cat_label, c_count, c_sum, c_pct in cat_rows:
        lines.append(f"| {cat_label} | `{cat_code}` | {c_count} | {c_sum:.2f} | {c_pct:.2f}% |")

    if embed_png_charts:
        lines.extend(["", "![Udział kategorii w wydatkach](wykresy/02_wydatki_kategorie.png)"])

    lines.extend([
        "",
        "## 4. Top 10 najczęściej kupowanych produktów i największych pozycji kosztowych",
        "",
        "### 4.1. Top 10 najczęściej kupowanych produktów (po normalizacji nazw)",
        "",
        "| # | Produkt | Liczba zakupów | Łączna ilość | Łączna kwota (PLN) | Średnia cena na paragonie (PLN) |",
        "| ---: | --- | ---: | ---: | ---: | ---: |",
    ])
    if top_frequent:
        for idx, agg in enumerate(top_frequent, start=1):
            name = agg.display_counts.most_common(1)[0][0]
            qty_str = (
                format(agg.total_qty.normalize(), "f")
                if agg.total_qty != agg.total_qty.to_integral_value()
                else str(int(agg.total_qty))
            )
            lines.append(
                f"| {idx} | {name} | {agg.occurrences} | {qty_str} | {agg.total_spend:.2f} | {_avg(agg.total_spend, agg.occurrences):.2f} |"
            )
    else:
        lines.append("| 1 | Brak pozycji | 0 | 0 | 0.00 | 0.00 |")

    lines.extend([
        "",
        "### 4.2. Top 10 największych pozycji kosztowych (łącznie wg produktu)",
        "",
        "| # | Produkt | Kategoria | Wystąpienia | Łączna kwota (PLN) | % wydatków na pozycje |",
        "| ---: | --- | --- | ---: | ---: | ---: |",
    ])
    if top_cost_products:
        for idx, agg in enumerate(top_cost_products, start=1):
            name = agg.display_counts.most_common(1)[0][0]
            top_cat = agg.category_counts.most_common(1)[0][0]
            lines.append(
                f"| {idx} | {name} | `{top_cat}` | {agg.occurrences} | {agg.total_spend:.2f} | {_pct(agg.total_spend, total_items_spend):.2f}% |"
            )
    else:
        lines.append("| 1 | Brak pozycji | `inne` | 0 | 0.00 | 0.00% |")

    if embed_png_charts:
        lines.extend(["", "![TOP 10 produktów po normalizacji nazw](wykresy/04_top10_produkty.png)"])

    lines.extend([
        "",
        "### 4.3. Top 10 najdroższych pojedynczych pozycji na paragonach",
        "",
        "| # | Produkt | Sklep | Data | Wartość końcowa (PLN) |",
        "| ---: | --- | --- | --- | ---: |",
    ])
    if top_single_items:
        for idx, (name, store, dt, val) in enumerate(top_single_items, start=1):
            lines.append(f"| {idx} | {name} | {store} | {dt} | {val:.2f} |")
    else:
        lines.append("| 1 | Brak pozycji | - | - | 0.00 |")

    lines.extend([
        "",
        "## 5. Sekcja anomalii (nieczytelne pliki, rozbieżności względem `SUMA PLN`, daty poza zakresem i duplikaty)",
        "",
        f"- **Pliki wymagające weryfikacji (`do_sprawdzenia.csv`):** {len(flagged)}",
        f"- **Pliki nieczytelne (`czytelny=false`):** {len(unreadable_receipts)}",
        f"- **Unikalne paragony wykluczone jako spoza zakresu `{date_start.isoformat()}` – `{date_end.isoformat()}`:** {len(out_of_range_receipts)}",
        f"- **Potencjalne duplikaty:** {len(duplicate_receipts)}",
        "",
    ])
    if flagged:
        lines.extend([
            "| Plik | Data | Sklep | Suma pozycji (PLN) | SUMA PLN | Różnica (PLN) | Czytelny | Powód |",
            "| --- | --- | --- | ---: | ---: | ---: | --- | --- |",
        ])
        for rec in flagged:
            s_pln = f"{rec.suma_pln:.2f}" if rec.suma_pln is not None else "-"
            diff_str = f"{rec.roznica_pln:+.2f}" if rec.roznica_pln is not None else "-"
            reasons = "; ".join(rec.powod_sprawdzenia)
            lines.append(
                f"| `{rec.nazwa_pliku}` | {rec.data or '-'} | {rec.sklep} | {rec.suma_pozycji_pln:.2f} | {s_pln} | {diff_str} | {'tak' if rec.czytelny else 'nie'} | {reasons} |"
            )
    else:
        lines.append("Brak anomalii — wszystkie paragony przeszły walidację w tolerancji 0,05 PLN.")

    lines.extend([
        "",
        "## 6. 3 konkretne wnioski oszczędnościowe oparte na TOP 3 obszarach kosztowych (bez kosztów medycznych/stałych)",
        "",
    ])
    lines.extend(build_dynamic_savings_recommendations(included, cat_sums, cat_counts, total_items_spend))

    report_path.write_text("\n".join(lines), encoding="utf-8")
    return report_path
