"""Interaktywne wykresy natywne Fleta (`flet_charts`) — bez matplotlib."""

from __future__ import annotations

from decimal import Decimal

import flet as ft
import flet_charts as fch

from .analytics import CategoryPoint, MonthlyPoint, StorePoint

_CATEGORY_SHORT: dict[str, str] = {
    "owoce_warzywa": "Owoce",
    "nabial_jaja": "Nabiał",
    "pieczywo_sypkie": "Piecz.",
    "napoje_kawa_herbata": "Napoje",
    "przekaski": "Przekąs.",
    "chemia_dom": "Chemia",
    "gastronomia": "Gastro",
    "zdrowie_uslugi": "Zdrowie",
    "apteka_leki": "Apteka",
    "odziez_dom_prezenty": "Dom/Pre.",
    "kultura_rozrywka": "Kultura",
    "inne": "Inne",
}

_PALETTE = [
    ft.Colors.INDIGO_500,
    ft.Colors.TEAL_500,
    ft.Colors.AMBER_600,
    ft.Colors.BLUE_500,
    ft.Colors.DEEP_ORANGE_400,
    ft.Colors.CYAN_600,
    ft.Colors.PURPLE_400,
    ft.Colors.GREEN_600,
    ft.Colors.PINK_400,
    ft.Colors.BLUE_GREY_500,
]


def _shorten(text: str, limit: int = 8) -> str:
    clean = (text or "").strip()
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)] + "…"


def _fmt_pln(val: Decimal) -> str:
    return f"{val:,.2f} zł".replace(",", " ")


def _empty_placeholder(message: str) -> ft.Container:
    return ft.Container(
        content=ft.Text(message, color=ft.Colors.GREY_600, italic=True),
        alignment=ft.Alignment(0, 0),
        height=220,
    )


def build_monthly_chart(series: list[MonthlyPoint]) -> ft.Control:
    """Buduje interaktywny wykres słupkowy wydatków miesięcznych."""
    if not series or all(p.total_pln <= 0 for p in series):
        return _empty_placeholder("Brak wydatków w wybranym zakresie dat.")

    max_val = max(float(p.total_pln) for p in series)
    groups: list[fch.BarChartGroup] = []
    bottom_labels: list[fch.ChartAxisLabel] = []

    for idx, point in enumerate(series):
        short_label = point.ym_code[5:] + "/" + point.ym_code[2:4] if len(point.ym_code) == 7 else point.label
        groups.append(
            fch.BarChartGroup(
                x=idx,
                rods=[
                    fch.BarChartRod(
                        from_y=0,
                        to_y=float(point.total_pln),
                        width=28 if len(series) <= 6 else 18,
                        color=ft.Colors.BLUE_600,
                        border_radius=ft.BorderRadius.only(top_left=6, top_right=6),
                        tooltip=fch.BarChartRodTooltip(
                            text=f"{point.label}\n{_fmt_pln(point.total_pln)} ({point.count} par.)",
                        ),
                    )
                ],
            )
        )
        bottom_labels.append(
            fch.ChartAxisLabel(
                value=idx,
                label=ft.Text(short_label, size=11, weight=ft.FontWeight.W_500),
            )
        )

    return fch.BarChart(
        groups=groups,
        interactive=True,
        height=240,
        min_y=0,
        max_y=max_val * 1.22,
        horizontal_grid_lines=fch.ChartGridLines(color=ft.Colors.GREY_300, width=0.7),
        border=ft.Border.all(0, ft.Colors.TRANSPARENT),
        left_axis=fch.ChartAxis(label_size=48, show_labels=True),
        bottom_axis=fch.ChartAxis(labels=bottom_labels, label_size=32, show_labels=True),
    )


def build_categories_chart(series: list[CategoryPoint]) -> ft.Control:
    """Buduje interaktywny wykres wydatków wg kategorii (z czytelną legendą pod spodem)."""
    if not series:
        return _empty_placeholder("Brak pozycji produktowych w wybranym okresie.")

    shown = series[:10]
    max_val = max(float(p.total_pln) for p in shown)
    groups: list[fch.BarChartGroup] = []
    bottom_labels: list[fch.ChartAxisLabel] = []

    for idx, point in enumerate(shown):
        color = _PALETTE[idx % len(_PALETTE)]
        groups.append(
            fch.BarChartGroup(
                x=idx,
                rods=[
                    fch.BarChartRod(
                        from_y=0,
                        to_y=float(point.total_pln),
                        width=20 if len(shown) <= 8 else 14,
                        color=color,
                        border_radius=ft.BorderRadius.only(top_left=5, top_right=5),
                        tooltip=fch.BarChartRodTooltip(
                            text=f"{point.label}\n{_fmt_pln(point.total_pln)} ({point.pct:.1f}%)",
                        ),
                    )
                ],
            )
        )
        bottom_labels.append(
            fch.ChartAxisLabel(
                value=idx,
                label=ft.Text(_CATEGORY_SHORT.get(point.code, _shorten(point.label, 6)), size=9),
            )
        )

    chart = fch.BarChart(
        groups=groups,
        interactive=True,
        height=230,
        min_y=0,
        max_y=max_val * 1.22,
        horizontal_grid_lines=fch.ChartGridLines(color=ft.Colors.GREY_300, width=0.7),
        border=ft.Border.all(0, ft.Colors.TRANSPARENT),
        left_axis=fch.ChartAxis(label_size=48, show_labels=True),
        bottom_axis=fch.ChartAxis(labels=bottom_labels, label_size=30, show_labels=True),
    )

    # Kompaktowa lista słupkowa pod wykresem (idealna na ekran telefonu)
    legend_rows: list[ft.Control] = []
    denom = float(series[0].total_pln) if series[0].total_pln > 0 else 1.0
    for idx, point in enumerate(series):
        color = _PALETTE[idx % len(_PALETTE)]
        legend_rows.append(
            ft.Column(
                spacing=2,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(point.label, size=12, weight=ft.FontWeight.W_500),
                            ft.Text(f"{_fmt_pln(point.total_pln)} ({point.pct:.1f}%)", size=12),
                        ],
                    ),
                    ft.ProgressBar(
                        value=min(1.0, float(point.total_pln) / denom),
                        color=color,
                        bgcolor=ft.Colors.GREY_200,
                        height=6,
                        border_radius=4,
                    ),
                ],
            )
        )

    return ft.Column(spacing=12, controls=[chart, ft.Column(spacing=6, controls=legend_rows)])


def build_top_stores_chart(stores: list[StorePoint]) -> ft.Control:
    """Buduje interaktywny wykres TOP 10 sklepów wg wydatków."""
    if not stores:
        return _empty_placeholder("Brak paragonów w wybranym okresie.")

    max_val = max(float(s.total_pln) for s in stores)
    groups: list[fch.BarChartGroup] = []
    bottom_labels: list[fch.ChartAxisLabel] = []

    for idx, store in enumerate(stores):
        color = _PALETTE[idx % len(_PALETTE)]
        groups.append(
            fch.BarChartGroup(
                x=idx,
                rods=[
                    fch.BarChartRod(
                        from_y=0,
                        to_y=float(store.total_pln),
                        width=20 if len(stores) <= 8 else 14,
                        color=color,
                        border_radius=ft.BorderRadius.only(top_left=5, top_right=5),
                        tooltip=fch.BarChartRodTooltip(
                            text=f"{store.name}\n{_fmt_pln(store.total_pln)} ({store.visits} wiz.)",
                        ),
                    )
                ],
            )
        )
        bottom_labels.append(
            fch.ChartAxisLabel(
                value=idx,
                label=ft.Text(_shorten(store.name, 7), size=9),
            )
        )

    chart = fch.BarChart(
        groups=groups,
        interactive=True,
        height=230,
        min_y=0,
        max_y=max_val * 1.22,
        horizontal_grid_lines=fch.ChartGridLines(color=ft.Colors.GREY_300, width=0.7),
        border=ft.Border.all(0, ft.Colors.TRANSPARENT),
        left_axis=fch.ChartAxis(label_size=48, show_labels=True),
        bottom_axis=fch.ChartAxis(labels=bottom_labels, label_size=30, show_labels=True),
    )

    list_rows = [
        ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            controls=[
                ft.Text(f"{i}. {s.name}", size=12, expand=True, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Text(f"{s.visits} wiz. · {_fmt_pln(s.total_pln)}", size=12, weight=ft.FontWeight.W_500),
            ],
        )
        for i, s in enumerate(stores, start=1)
    ]

    return ft.Column(spacing=10, controls=[chart, ft.Column(spacing=4, controls=list_rows)])
