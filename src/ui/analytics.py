"""Agregacje finansowe oparte na Decimal dla dashboardu GUI Flet."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from ..config import ALLOWED_CATEGORIES, CATEGORY_LABELS
from ..normalize import normalize_product_name
from ..report import build_dynamic_savings_recommendations
from ..schemas import ValidatedReceipt
from ..validator import (
    is_in_analysis_scope,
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


@dataclass(frozen=True)
class MonthlyPoint:
    ym_code: str
    label: str
    total_pln: Decimal
    count: int


@dataclass(frozen=True)
class CategoryPoint:
    code: str
    label: str
    total_pln: Decimal
    pct: Decimal
    item_count: int


@dataclass(frozen=True)
class StorePoint:
    name: str
    total_pln: Decimal
    pct: Decimal
    visits: int


@dataclass(frozen=True)
class ProductPoint:
    name: str
    total_pln: Decimal
    occurrences: int
    total_qty: Decimal


@dataclass(frozen=True)
class DashboardSummary:
    date_start: date
    date_end: date
    total_spend: Decimal
    included_count: int
    total_files: int
    flagged_count: int
    avg_basket: Decimal
    total_discounts: Decimal
    discount_rate_pct: Decimal
    total_items_spend: Decimal
    monthly_series: list[MonthlyPoint]
    category_series: list[CategoryPoint]
    top_stores: list[StorePoint]
    top_products: list[ProductPoint]
    savings_tips: list[str]


def compute_dashboard_data(
    receipts: list[ValidatedReceipt],
    date_start: date,
    date_end: date,
) -> DashboardSummary:
    """Przelicza KPI, serie wykresów oraz 3 dynamiczne wnioski wyłącznie w `Decimal`."""
    included = [r for r in receipts if is_in_analysis_scope(r, date_start=date_start, date_end=date_end)]
    flagged_count = sum(1 for r in receipts if r.do_sprawdzenia)

    total_spend = _q2(sum((receipt_effective_total(r) for r in included), ZERO))
    total_discounts = _q2(sum((r.rabaty_lacznie for r in included), ZERO))
    included_count = len(included)
    avg_basket = _avg(total_spend, included_count)
    gross_before = _q2(total_spend + total_discounts)
    discount_rate_pct = _pct(total_discounts, gross_before)

    month_defs = list_months_in_range(date_start, date_end)
    month_buckets: dict[str, list[ValidatedReceipt]] = defaultdict(list)
    for rec in included:
        if rec.data and len(rec.data) >= 7:
            month_buckets[rec.data[:7]].append(rec)

    monthly_series = [
        MonthlyPoint(
            ym_code=ym,
            label=label,
            total_pln=_q2(sum((receipt_effective_total(r) for r in month_buckets.get(ym, [])), ZERO)),
            count=len(month_buckets.get(ym, [])),
        )
        for ym, label in month_defs
    ]

    cat_counts: dict[str, int] = {c: 0 for c in ALLOWED_CATEGORIES}
    cat_sums: dict[str, Decimal] = {c: ZERO for c in ALLOWED_CATEGORIES}
    store_sums: dict[str, Decimal] = defaultdict(lambda: ZERO)
    store_counts: dict[str, int] = defaultdict(int)
    prod_sums: dict[str, Decimal] = defaultdict(lambda: ZERO)
    prod_qty: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    prod_occ: dict[str, int] = defaultdict(int)
    prod_disp: dict[str, Counter[str]] = defaultdict(Counter)

    for rec in included:
        store_sums[rec.sklep] = _q2(store_sums[rec.sklep] + receipt_effective_total(rec))
        store_counts[rec.sklep] += 1
        for item in rec.pozycje:
            cat = item.kategoria if item.kategoria in cat_sums else "inne"
            cat_counts[cat] += 1
            cat_sums[cat] = _q2(cat_sums[cat] + item.wartosc_koncowa)

            key, disp = normalize_product_name(item.nazwa_produktu)
            prod_sums[key] = _q2(prod_sums[key] + item.wartosc_koncowa)
            prod_qty[key] += item.ilosc
            prod_occ[key] += 1
            prod_disp[key][disp] += 1

    total_items_spend = _q2(sum(cat_sums.values(), ZERO))
    category_series = sorted(
        [
            CategoryPoint(
                code=cat,
                label=CATEGORY_LABELS.get(cat, cat),
                total_pln=cat_sums[cat],
                pct=_pct(cat_sums[cat], total_items_spend),
                item_count=cat_counts[cat],
            )
            for cat in ALLOWED_CATEGORIES
            if cat_sums[cat] > ZERO
        ],
        key=lambda x: (-x.total_pln, -x.item_count, x.code),
    )

    top_stores = sorted(
        [
            StorePoint(
                name=store,
                total_pln=total,
                pct=_pct(total, total_spend),
                visits=store_counts[store],
            )
            for store, total in store_sums.items()
        ],
        key=lambda x: (-x.total_pln, -x.visits, x.name),
    )[:10]

    top_products = sorted(
        [
            ProductPoint(
                name=prod_disp[k].most_common(1)[0][0],
                total_pln=prod_sums[k],
                occurrences=prod_occ[k],
                total_qty=prod_qty[k],
            )
            for k in prod_sums
        ],
        key=lambda x: (-x.total_pln, -x.occurrences, x.name),
    )[:10]

    savings_tips = build_dynamic_savings_recommendations(
        included=included,
        cat_sums=cat_sums,
        cat_counts=cat_counts,
        total_items_spend=total_items_spend,
    )

    return DashboardSummary(
        date_start=date_start,
        date_end=date_end,
        total_spend=total_spend,
        included_count=included_count,
        total_files=len(receipts),
        flagged_count=flagged_count,
        avg_basket=avg_basket,
        total_discounts=total_discounts,
        discount_rate_pct=discount_rate_pct,
        total_items_spend=total_items_spend,
        monthly_series=monthly_series,
        category_series=category_series,
        top_stores=top_stores,
        top_products=top_products,
        savings_tips=savings_tips,
    )
