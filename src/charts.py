"""Opcjonalny generator wykresów PNG (matplotlib) — używany wyłącznie w trybie CLI."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .config import ALLOWED_CATEGORIES, CATEGORY_LABELS, DATE_END, DATE_START
from .normalize import normalize_product_name
from .schemas import ValidatedReceipt
from .validator import is_in_analysis_scope, list_months_in_range, receipt_effective_total

ZERO = Decimal("0.00")
TWO_PLACES = Decimal("0.01")


def _q2(val: Decimal) -> Decimal:
    return val.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def generate_charts(
    receipts: list[ValidatedReceipt],
    output_dir: Path,
    *,
    date_start: date = DATE_START,
    date_end: date = DATE_END,
) -> dict[str, Path]:
    """Tworzy 4 wykresy PNG (300 DPI) w output/wykresy/ (wymaga opcjonalnego `matplotlib`)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "axes.edgecolor": "#CBD5E1",
        "axes.linewidth": 0.8,
        "axes.grid": True,
        "grid.color": "#E2E8F0",
        "grid.linestyle": "--",
        "grid.linewidth": 0.6,
    })

    charts_dir = output_dir / "wykresy"
    charts_dir.mkdir(parents=True, exist_ok=True)

    included = [r for r in receipts if is_in_analysis_scope(r, date_start=date_start, date_end=date_end)]

    month_defs = list_months_in_range(date_start, date_end)
    if not month_defs:
        month_defs = [(date_start.strftime("%Y-%m"), date_start.strftime("%Y-%m"))]

    m_sums: list[float] = []
    m_counts: list[int] = []
    m_labels: list[str] = []
    for ym, label in month_defs:
        recs = [r for r in included if (r.data or "").startswith(ym)]
        m_sum = _q2(sum((receipt_effective_total(r) for r in recs), ZERO))
        m_sums.append(float(m_sum))
        m_counts.append(len(recs))
        m_labels.append(label.replace(", ", "\n"))

    p_monthly = charts_dir / "01_wydatki_miesieczne.png"
    fig, ax = plt.subplots(figsize=(8.5, 5.0), dpi=300)
    colors = ["#2563EB", "#1D4ED8", "#3B82F6"]
    bar_colors = [colors[i % len(colors)] for i in range(len(m_labels))]
    bars = ax.bar(m_labels, m_sums, color=bar_colors, width=0.52, zorder=3)
    ax.set_axisbelow(True)
    ax.yaxis.grid(True)
    ax.xaxis.grid(False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title(
        f"Wydatki miesięczne ({date_start.isoformat()} – {date_end.isoformat()})",
        fontsize=13,
        fontweight="bold",
        pad=14,
        color="#0F172A",
    )
    ax.set_ylabel("Kwota (zł)", fontsize=10, color="#334155")
    max_m = max(m_sums) if m_sums and max(m_sums) > 0 else 100.0
    ax.set_ylim(0, max_m * 1.22)
    for bar, val, cnt in zip(bars, m_sums, m_counts):
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + max_m * 0.025,
            f"{val:,.2f} zł\n({cnt} par.)".replace(",", " "),
            ha="center",
            va="bottom",
            fontsize=9.5,
            fontweight="bold",
            color="#0F172A",
        )
    fig.tight_layout()
    fig.savefig(p_monthly, dpi=300)
    plt.close(fig)

    cat_totals: dict[str, Decimal] = {c: ZERO for c in ALLOWED_CATEGORIES}
    for rec in included:
        for item in rec.pozycje:
            cat = item.kategoria if item.kategoria in cat_totals else "inne"
            cat_totals[cat] = _q2(cat_totals[cat] + item.wartosc_koncowa)

    total_items_spend = _q2(sum(cat_totals.values(), ZERO))
    cat_rows = [
        (
            CATEGORY_LABELS.get(c, c),
            float(val),
            float((val / total_items_spend * Decimal("100")) if total_items_spend > ZERO else ZERO),
        )
        for c, val in cat_totals.items()
        if val > ZERO or len(included) == 0
    ]
    cat_rows.sort(key=lambda x: (-x[1], x[0]))
    if not cat_rows:
        cat_rows = [("Brak danych", 0.0, 0.0)]

    p_cats = charts_dir / "02_wydatki_kategorie.png"
    fig, ax = plt.subplots(figsize=(9.5, max(4.5, 0.48 * len(cat_rows) + 1.5)), dpi=300)
    c_labels = [r[0] for r in reversed(cat_rows)]
    c_vals = [r[1] for r in reversed(cat_rows)]
    c_pcts = [r[2] for r in reversed(cat_rows)]
    bars = ax.barh(c_labels, c_vals, color="#0D9488", height=0.62, zorder=3)
    ax.set_axisbelow(True)
    ax.xaxis.grid(True)
    ax.yaxis.grid(False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("Udział kategorii w wydatkach", fontsize=13, fontweight="bold", pad=12, color="#0F172A")
    ax.set_xlabel("Kwota (zł)", fontsize=10, color="#334155")
    max_c = max(c_vals) if c_vals and max(c_vals) > 0 else 100.0
    ax.set_xlim(0, max_c * 1.32)
    for bar, val, pct in zip(bars, c_vals, c_pcts):
        ax.text(
            bar.get_width() + max_c * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{val:,.2f} zł ({pct:.1f}%)".replace(",", " "),
            va="center",
            ha="left",
            fontsize=9,
            color="#0F172A",
        )
    fig.tight_layout()
    fig.savefig(p_cats, dpi=300)
    plt.close(fig)

    store_sums: dict[str, Decimal] = defaultdict(lambda: ZERO)
    store_counts: dict[str, int] = defaultdict(int)
    for rec in included:
        store_sums[rec.sklep] = _q2(store_sums[rec.sklep] + receipt_effective_total(rec))
        store_counts[rec.sklep] += 1

    store_rows = sorted(
        [(s, float(v), store_counts[s]) for s, v in store_sums.items()],
        key=lambda x: (-x[1], -x[2], x[0]),
    )[:10]
    if not store_rows:
        store_rows = [("Brak danych", 0.0, 0)]

    p_stores = charts_dir / "03_top10_sklepy.png"
    fig, ax = plt.subplots(figsize=(9.5, max(4.5, 0.5 * len(store_rows) + 1.5)), dpi=300)
    s_labels = [r[0] for r in reversed(store_rows)]
    s_vals = [r[1] for r in reversed(store_rows)]
    s_cnts = [r[2] for r in reversed(store_rows)]
    bars = ax.barh(s_labels, s_vals, color="#4F46E5", height=0.62, zorder=3)
    ax.set_axisbelow(True)
    ax.xaxis.grid(True)
    ax.yaxis.grid(False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title("TOP 10 sklepów wg wydatków", fontsize=13, fontweight="bold", pad=12, color="#0F172A")
    ax.set_xlabel("Kwota (zł)", fontsize=10, color="#334155")
    max_s = max(s_vals) if s_vals and max(s_vals) > 0 else 100.0
    ax.set_xlim(0, max_s * 1.32)
    for bar, val, cnt in zip(bars, s_vals, s_cnts):
        ax.text(
            bar.get_width() + max_s * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{val:,.2f} zł ({cnt} wiz.)".replace(",", " "),
            va="center",
            ha="left",
            fontsize=9,
            color="#0F172A",
        )
    fig.tight_layout()
    fig.savefig(p_stores, dpi=300)
    plt.close(fig)

    prod_sums: dict[str, Decimal] = defaultdict(lambda: ZERO)
    prod_cnts: dict[str, int] = defaultdict(int)
    prod_names: dict[str, Counter[str]] = defaultdict(Counter)
    for rec in included:
        for item in rec.pozycje:
            key, disp = normalize_product_name(item.nazwa_produktu)
            prod_sums[key] = _q2(prod_sums[key] + item.wartosc_koncowa)
            prod_cnts[key] += 1
            prod_names[key][disp] += 1

    prod_rows = sorted(
        [(prod_names[k].most_common(1)[0][0], float(v), prod_cnts[k]) for k, v in prod_sums.items()],
        key=lambda x: (-x[1], -x[2], x[0]),
    )[:10]
    if not prod_rows:
        prod_rows = [("Brak danych", 0.0, 0)]

    p_prods = charts_dir / "04_top10_produkty.png"
    fig, ax = plt.subplots(figsize=(9.5, max(4.5, 0.5 * len(prod_rows) + 1.5)), dpi=300)
    pr_labels = [r[0] for r in reversed(prod_rows)]
    pr_vals = [r[1] for r in reversed(prod_rows)]
    pr_cnts = [r[2] for r in reversed(prod_rows)]
    bars = ax.barh(pr_labels, pr_vals, color="#D97706", height=0.62, zorder=3)
    ax.set_axisbelow(True)
    ax.xaxis.grid(True)
    ax.yaxis.grid(False)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.set_title(
        "TOP 10 produktów wg wydatków (po normalizacji nazw)",
        fontsize=13,
        fontweight="bold",
        pad=12,
        color="#0F172A",
    )
    ax.set_xlabel("Kwota (zł)", fontsize=10, color="#334155")
    max_p = max(pr_vals) if pr_vals and max(pr_vals) > 0 else 100.0
    ax.set_xlim(0, max_p * 1.32)
    for bar, val, cnt in zip(bars, pr_vals, pr_cnts):
        ax.text(
            bar.get_width() + max_p * 0.015,
            bar.get_y() + bar.get_height() / 2.0,
            f"{val:,.2f} zł ({cnt} szt./zak.)".replace(",", " "),
            va="center",
            ha="left",
            fontsize=9,
            color="#0F172A",
        )
    fig.tight_layout()
    fig.savefig(p_prods, dpi=300)
    plt.close(fig)

    return {
        "wydatki_miesieczne": p_monthly,
        "wydatki_kategorie": p_cats,
        "top10_sklepy": p_stores,
        "top10_produkty": p_prods,
    }
