"""Responsywny interfejs GUI we Flet 1.1+ (Windows desktop + Android mobile)."""

from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import re
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

import flet as ft

from ..config import (
    CATEGORY_LABELS,
    DEFAULT_BASE_URLS,
    DEFAULT_MODELS,
    LLMProviderConfig,
    PROVIDER_LABELS,
    SUPPORTED_EXTENSIONS,
    current_month_range,
    current_quarter_range,
)
from ..excel_exporter import export_excel
from ..exporter import export_csvs
from ..extractor import (
    CancelledExtractionError,
    DailyQuotaExhaustedError,
    MissingApiKeyError,
    ReceiptExtractor,
    compute_file_sha256,
)
from ..report import generate_markdown_report
from ..schemas import ExtractedReceipt, ValidatedReceipt
from ..storage_paths import AppStoragePaths
from ..validator import (
    flag_potential_duplicates,
    is_in_analysis_scope,
    revalidate_date_range,
    validate_receipt,
)
from .analytics import compute_dashboard_data
from .charts_flet import (
    build_categories_chart,
    build_monthly_chart,
    build_top_stores_chart,
)
from .client_storage import ClientStorageManager
from .session_store import load_session_receipts, save_session_receipts


def _fmt_pln(val: Optional[Decimal]) -> str:
    if val is None:
        return "—"
    return f"{val:,.2f} zł".replace(",", " ")


def _strip_md_bold(text: str) -> str:
    return re.sub(r"\*\*(.*?)\*\*", r"\1", text).replace("`", "")


def _is_mobile_platform(page: ft.Page) -> bool:
    plat = str(getattr(page, "platform", "")).lower()
    return "android" in plat or "ios" in plat


def _safe_date_parse(raw: str) -> Optional[date]:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


class ParagonyApp:
    """Główny kontroler stanu i widoków aplikacji Paragony Pipeline."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.paths = AppStoragePaths.default()
        self.paths.ensure_dirs()
        self.storage = ClientStorageManager(page)

        self.file_picker = ft.FilePicker()
        self.share_service = ft.Share()
        if hasattr(page, "services"):
            page.services.append(self.file_picker)
            page.services.append(self.share_service)

        self.provider_config = LLMProviderConfig()
        self.date_start, self.date_end = current_quarter_range()
        self.selected_files: list[Path] = []
        self.receipts: list[ValidatedReceipt] = load_session_receipts(self.paths.state_file)
        self.cancel_event = threading.Event()
        self.is_processing = False
        self.current_tab = 0

        # Kontenery zakładek
        self._body_container = ft.Container(expand=True, padding=ft.Padding.all(12))
        self._tab_views: list[ft.Control] = []

        # Kontrolki Zakładki 1: Skanuj
        self._selected_summary_text = ft.Text("Nie wybrano żadnych plików.", size=13)
        self._selected_list_col = ft.Column(spacing=4, scroll=ft.ScrollMode.AUTO, height=110)
        self._date_start_field = ft.TextField(
            label="Od (YYYY-MM-DD)",
            value=self.date_start.isoformat(),
            dense=True,
            expand=True,
        )
        self._date_end_field = ft.TextField(
            label="Do (YYYY-MM-DD)",
            value=self.date_end.isoformat(),
            dense=True,
            expand=True,
        )
        self._force_reprocess_switch = ft.Switch(
            label="Ignoruj cache SHA-256 (wymuś ponowne wywołanie API)",
            value=False,
        )
        self._cache_info_text = ft.Text(self._cache_status_label(), size=12, color=ft.Colors.GREY_700)
        self._progress_bar = ft.ProgressBar(value=0, visible=False)
        self._progress_label = ft.Text("", size=13, weight=ft.FontWeight.W_500)
        self._current_preview_img = ft.Image(
            src="",
            width=120,
            height=120,
            fit=ft.BoxFit.CONTAIN,
            visible=False,
            border_radius=8,
        )
        self._current_file_text = ft.Text("", size=12, color=ft.Colors.GREY_700)
        self._log_col = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, height=120)
        self._start_btn = ft.FilledButton(
            content="Przetwarzaj wybrane",
            icon=ft.Icons.PLAY_ARROW,
            on_click=self._on_start_processing,
        )
        self._stop_btn = ft.OutlinedButton(
            content="Zatrzymaj",
            icon=ft.Icons.STOP,
            on_click=self._on_stop_processing,
            disabled=True,
        )

        # Kontenery Zakładki 2: Dashboard
        self._dashboard_content = ft.Column(spacing=14)

        # Kontrolki Zakładki 3: Paragony i Anomalie
        self._receipt_filter_mode = "scope"
        self._search_field = ft.TextField(
            label="Szukaj (sklep, plik, produkt)",
            prefix_icon=ft.Icons.SEARCH,
            dense=True,
            expand=True,
            on_change=self._on_receipt_search_change,
        )
        self._store_filter_dd = ft.Dropdown(
            label="Sklep",
            dense=True,
            value="__ALL__",
            options=[ft.dropdown.Option(key="__ALL__", text="Wszystkie sklepy")],
            on_select=self._on_store_filter_change,
        )
        self._receipts_list_col = ft.Column(spacing=8)

        # Kontrolki Zakładki 4: Ustawienia (BYOK)
        self._provider_dd = ft.Dropdown(
            label="Dostawca LLM",
            value=self.provider_config.provider,
            options=[
                ft.dropdown.Option(key="gemini", text=PROVIDER_LABELS["gemini"]),
                ft.dropdown.Option(key="openai", text=PROVIDER_LABELS["openai"]),
                ft.dropdown.Option(key="anthropic", text=PROVIDER_LABELS["anthropic"]),
            ],
            on_select=self._on_provider_changed,
        )
        self._api_key_field = ft.TextField(
            label="API Key (zapisywany wyłącznie lokalnie)",
            password=True,
            can_reveal_password=True,
            value="",
            hint_text="Wklej swój klucz API (dla lokalnej Ollamy może być pusty)",
        )
        self._model_field = ft.TextField(
            label="Model",
            value=self.provider_config.model,
            hint_text="np. gemini-3.5-flash-lite, gpt-4o-mini, claude-3-5-haiku-latest",
        )
        self._base_url_field = ft.TextField(
            label="Base URL (opcjonalny)",
            value=self.provider_config.base_url,
            hint_text="np. https://openrouter.ai/api/v1 lub http://localhost:11434/v1",
        )
        self._settings_status_text = ft.Text("", size=13)
        self._test_conn_btn = ft.OutlinedButton(
            content="Testuj połączenie",
            icon=ft.Icons.WIFI_TETHERING,
            on_click=self._on_test_connection,
        )

    def _cache_status_label(self) -> str:
        cnt = sum(1 for p in self.paths.cache_dir.glob("*.json") if p.is_file()) if self.paths.cache_dir.exists() else 0
        return f"Cache SHA-256: {cnt} plików · {self.paths.cache_dir}"

    def _notify(self, message: str, is_error: bool = False) -> None:
        snack = ft.SnackBar(
            content=ft.Text(message, color=ft.Colors.WHITE if is_error else None),
            bgcolor=ft.Colors.RED_700 if is_error else None,
        )
        self.page.show_dialog(snack)

    async def initialize(self) -> None:
        self.page.title = "Paragony Pipeline — Skaner i Analiza"
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.padding = 0

        self.provider_config = await self.storage.load_provider_config()
        self.date_start, self.date_end = await self.storage.load_date_filter()

        self._date_start_field.value = self.date_start.isoformat()
        self._date_end_field.value = self.date_end.isoformat()

        self._provider_dd.value = self.provider_config.provider
        self._api_key_field.value = self.provider_config.api_key
        self._model_field.value = self.provider_config.model
        self._base_url_field.value = self.provider_config.base_url

        if self.receipts:
            revalidate_date_range(self.receipts, self.date_start, self.date_end)
            flag_potential_duplicates(self.receipts)

        self._tab_views = [
            self._build_scan_tab(),
            self._build_dashboard_tab(),
            self._build_receipts_tab(),
            self._build_settings_tab(),
        ]

        self._refresh_dashboard()
        self._refresh_receipts_view()

        nav_bar = ft.NavigationBar(
            selected_index=0,
            on_change=self._on_nav_change,
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.DOCUMENT_SCANNER, label="Skanuj"),
                ft.NavigationBarDestination(icon=ft.Icons.DASHBOARD, label="Dashboard"),
                ft.NavigationBarDestination(icon=ft.Icons.RECEIPT_LONG, label="Paragony"),
                ft.NavigationBarDestination(icon=ft.Icons.SETTINGS, label="Ustawienia"),
            ],
        )

        self._body_container.content = self._tab_views[0]
        self.page.appbar = ft.AppBar(
            title=ft.Text("Paragony Pipeline", weight=ft.FontWeight.BOLD),
            bgcolor=ft.Colors.SURFACE_CONTAINER_LOWEST,
            center_title=False,
        )
        self.page.navigation_bar = nav_bar
        self.page.add(self._body_container)
        self.page.update()

    def _on_nav_change(self, e: ft.ControlEvent) -> None:
        idx = int(e.control.selected_index or 0)
        self.current_tab = idx
        if idx == 1:
            self._refresh_dashboard()
        elif idx == 2:
            self._refresh_receipts_view()
        elif idx == 0:
            self._cache_info_text.value = self._cache_status_label()
        self._body_container.content = self._tab_views[idx]
        self.page.update()

    def _card(self, content: ft.Control, padding: int = 14) -> ft.Container:
        return ft.Container(
            content=content,
            padding=ft.Padding.all(padding),
            border_radius=12,
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
            bgcolor=ft.Colors.SURFACE,
        )

    # ------------------------------------------------------------------
    # Zakładka 1: Skanuj / Przetwarzaj
    # ------------------------------------------------------------------
    def _build_scan_tab(self) -> ft.Control:
        folder_btn = ft.OutlinedButton(
            content="Wybierz folder",
            icon=ft.Icons.FOLDER_OPEN,
            on_click=self._on_pick_folder,
            visible=not _is_mobile_platform(self.page),
        )
        quick_ranges = ft.Row(
            wrap=True,
            spacing=8,
            controls=[
                ft.OutlinedButton(
                    content="Bieżący kwartał",
                    on_click=lambda _: self._apply_quick_range(*current_quarter_range()),
                ),
                ft.OutlinedButton(
                    content="Bieżący miesiąc",
                    on_click=lambda _: self._apply_quick_range(*current_month_range()),
                ),
                ft.OutlinedButton(
                    content="X–XII 2026 (01.10–10.12)",
                    on_click=lambda _: self._apply_quick_range(date(2026, 10, 1), date(2026, 12, 10)),
                ),
            ],
        )

        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=12,
            controls=[
                self._card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            ft.Text("1. Wybór paragonów (.jpg, .jpeg, .png, .pdf)", size=16, weight=ft.FontWeight.BOLD),
                            ft.Row(
                                wrap=True,
                                spacing=10,
                                controls=[
                                    ft.FilledButton(
                                        content="Wybierz pliki",
                                        icon=ft.Icons.UPLOAD_FILE,
                                        on_click=self._on_pick_files,
                                    ),
                                    folder_btn,
                                    ft.TextButton(
                                        content="Wyczyść listę",
                                        icon=ft.Icons.CLEAR,
                                        on_click=self._on_clear_selected_files,
                                    ),
                                ],
                            ),
                            self._selected_summary_text,
                            self._selected_list_col,
                        ],
                    )
                ),
                self._card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            ft.Text("2. Zakres dat raportu i cache", size=16, weight=ft.FontWeight.BOLD),
                            ft.Row(
                                spacing=10,
                                controls=[
                                    self._date_start_field,
                                    self._date_end_field,
                                    ft.FilledButton(content="Zastosuj filtr", on_click=self._on_apply_date_filter),
                                ],
                            ),
                            quick_ranges,
                            self._force_reprocess_switch,
                            self._cache_info_text,
                        ],
                    )
                ),
                self._card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            ft.Text("3. Przetwarzanie", size=16, weight=ft.FontWeight.BOLD),
                            ft.Row(spacing=10, controls=[self._start_btn, self._stop_btn]),
                            self._progress_bar,
                            self._progress_label,
                            ft.Row(
                                spacing=12,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[self._current_preview_img, self._current_file_text],
                            ),
                            self._log_col,
                        ],
                    )
                ),
            ],
        )

    def _update_selected_files_ui(self) -> None:
        count = len(self.selected_files)
        if count == 0:
            self._selected_summary_text.value = "Nie wybrano żadnych plików."
        else:
            self._selected_summary_text.value = f"Wybrano plików: {count}"
        self._selected_list_col.controls = [
            ft.Text(f"• {p.name}", size=12) for p in self.selected_files[:100]
        ]
        if count > 100:
            self._selected_list_col.controls.append(ft.Text(f"... i jeszcze {count - 100} plików", size=12, italic=True))
        self.page.update()

    async def _on_pick_files(self, e: ft.ControlEvent) -> None:
        picked = await self.file_picker.pick_files(
            dialog_title="Wybierz paragony",
            allow_multiple=True,
            file_type=ft.FilePickerFileType.CUSTOM,
            allowed_extensions=["jpg", "jpeg", "png", "pdf"],
        )
        if not picked:
            return
        added = 0
        existing = {p.resolve() for p in self.selected_files}
        for pf in picked:
            target: Optional[Path] = None
            if pf.path:
                cand = Path(pf.path)
                if cand.is_file():
                    target = cand
            elif getattr(pf, "bytes", None):
                raw_bytes = pf.bytes
                digest = hashlib.sha256(raw_bytes).hexdigest()[:12]
                safe_name = f"{digest}_{pf.name}"
                dest = self.paths.temp_dir / safe_name
                dest.write_bytes(raw_bytes)
                target = dest
            if target is not None and target.suffix.lower() in SUPPORTED_EXTENSIONS:
                res = target.resolve()
                if res not in existing:
                    self.selected_files.append(target)
                    existing.add(res)
                    added += 1
        self._update_selected_files_ui()
        if added:
            self._notify(f"Dodano {added} plików do przetworzenia.")

    async def _on_pick_folder(self, e: ft.ControlEvent) -> None:
        folder = await self.file_picker.get_directory_path(dialog_title="Wybierz folder z paragonami")
        if not folder:
            return
        folder_path = Path(folder)
        if not folder_path.is_dir():
            return
        found = sorted(
            [p for p in folder_path.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS],
            key=lambda p: p.name.casefold(),
        )
        self.selected_files = found
        self._update_selected_files_ui()
        self._notify(f"Znaleziono {len(found)} obsługiwanych plików w folderze.")

    def _on_clear_selected_files(self, e: ft.ControlEvent) -> None:
        self.selected_files = []
        self._update_selected_files_ui()

    def _apply_quick_range(self, d_start: date, d_end: date) -> None:
        self._date_start_field.value = d_start.isoformat()
        self._date_end_field.value = d_end.isoformat()
        self.page.run_task(self._save_and_apply_dates, d_start, d_end)

    async def _on_apply_date_filter(self, e: ft.ControlEvent) -> None:
        d_start = _safe_date_parse(self._date_start_field.value or "")
        d_end = _safe_date_parse(self._date_end_field.value or "")
        if d_start is None or d_end is None or d_end < d_start:
            self._notify("Podaj poprawny zakres dat w formacie YYYY-MM-DD (Od <= Do).", is_error=True)
            return
        await self._save_and_apply_dates(d_start, d_end)

    async def _save_and_apply_dates(self, d_start: date, d_end: date) -> None:
        self.date_start = d_start
        self.date_end = d_end
        await self.storage.save_date_filter(d_start, d_end)
        if self.receipts:
            revalidate_date_range(self.receipts, d_start, d_end)
            flag_potential_duplicates(self.receipts)
            save_session_receipts(self.paths.state_file, self.receipts)
        self._refresh_dashboard()
        self._refresh_receipts_view()
        self._notify(f"Zastosowano filtr dat: {d_start.isoformat()} – {d_end.isoformat()}")
        self.page.update()

    def _on_stop_processing(self, e: ft.ControlEvent) -> None:
        if self.is_processing:
            self.cancel_event.set()
            self._progress_label.value = "Zatrzymywanie po bieżącym pliku..."
            self._stop_btn.disabled = True
            self.page.update()

    async def _on_start_processing(self, e: ft.ControlEvent) -> None:
        if self.is_processing:
            return
        if not self.selected_files:
            self._notify("Najpierw wybierz pliki lub folder z paragonami.", is_error=True)
            return

        cfg = await self.storage.load_provider_config()
        self.provider_config = cfg
        force = bool(self._force_reprocess_switch.value)

        extractor = ReceiptExtractor(
            cache_dir=self.paths.cache_dir,
            provider_config=cfg,
        )

        # Sprawdź, czy jakikolwiek plik wymaga API
        needs_api = force or any(not extractor.has_cache(compute_file_sha256(p)) for p in self.selected_files)
        if needs_api and not cfg.has_valid_credentials():
            self._notify(
                "Brak klucza API lub modelu. Przejdź do zakładki Ustawienia i skonfiguruj dostawcę.",
                is_error=True,
            )
            return

        self.is_processing = True
        self.cancel_event.clear()
        self._start_btn.disabled = True
        self._stop_btn.disabled = False
        self._progress_bar.visible = True
        self._progress_bar.value = 0
        self._log_col.controls.clear()
        total = len(self.selected_files)
        self._progress_label.value = f"Przygotowanie (0 / {total})..."
        self.page.update()

        results_by_hash: dict[str, ValidatedReceipt] = {r.hash_pliku: r for r in self.receipts}
        processed_now = 0
        stopped_early = False
        quota_msg: Optional[str] = None

        try:
            for idx, path in enumerate(self.selected_files, start=1):
                if self.cancel_event.is_set():
                    stopped_early = True
                    break

                self._progress_label.value = f"Przetwarzanie {idx} / {total}..."
                self._current_file_text.value = f"{path.name}"
                if path.suffix.lower() in {".jpg", ".jpeg", ".png"} and path.is_file():
                    self._current_preview_img.src = str(path)
                    self._current_preview_img.visible = True
                else:
                    self._current_preview_img.visible = False
                self.page.update()

                try:
                    res = await asyncio.to_thread(
                        extractor.extract,
                        path,
                        force,
                        self.cancel_event,
                    )
                    rec = validate_receipt(
                        raw=res.receipt,
                        filename=path.name,
                        file_hash=res.file_hash,
                        z_cache=res.from_cache,
                        date_start=self.date_start,
                        date_end=self.date_end,
                    )
                    results_by_hash[rec.hash_pliku] = rec
                    src_tag = "CACHE" if rec.z_cache else "API"
                    self._log_col.controls.insert(
                        0,
                        ft.Text(
                            f"[{idx}/{total}] ({src_tag}) {path.name} → {rec.sklep} | {rec.data or '-'} | {_fmt_pln(rec.suma_pln)} | {rec.status_walidacji}",
                            size=11,
                        ),
                    )
                    processed_now += 1
                except CancelledExtractionError:
                    stopped_early = True
                    break
                except DailyQuotaExhaustedError as exc:
                    quota_msg = str(exc)
                    stopped_early = True
                    break
                except MissingApiKeyError as exc:
                    quota_msg = str(exc)
                    stopped_early = True
                    break
                except Exception as exc:
                    f_hash = compute_file_sha256(path)
                    fallback = ExtractedReceipt(
                        data=None,
                        sklep="Nieznany",
                        pozycje=[],
                        suma_pln=None,
                        czytelny=False,
                        uwagi=f"Błąd przetwarzania: {type(exc).__name__}: {exc}"[:300],
                    )
                    rec = validate_receipt(
                        raw=fallback,
                        filename=path.name,
                        file_hash=f_hash,
                        z_cache=False,
                        date_start=self.date_start,
                        date_end=self.date_end,
                    )
                    results_by_hash[rec.hash_pliku] = rec
                    self._log_col.controls.insert(0, ft.Text(f"[{idx}/{total}] BŁĄD {path.name}: {exc}", size=11, color=ft.Colors.RED_700))

                self._progress_bar.value = idx / total
                self.page.update()
        finally:
            self.receipts = sorted(results_by_hash.values(), key=lambda r: (r.nazwa_pliku.casefold()))
            flag_potential_duplicates(self.receipts)
            save_session_receipts(self.paths.state_file, self.receipts)
            self.is_processing = False
            self._start_btn.disabled = False
            self._stop_btn.disabled = True
            self._current_preview_img.visible = False
            self._cache_info_text.value = self._cache_status_label()
            self._refresh_dashboard()
            self._refresh_receipts_view()

            if quota_msg:
                self._progress_label.value = f"Przerwano (limit/klucz API). Przetworzono: {processed_now}/{total}."
                self._notify(f"Przerwano: {quota_msg[:180]}", is_error=True)
            elif stopped_early:
                self._progress_label.value = f"Zatrzymano przez użytkownika ({processed_now}/{total})."
                self._notify(f"Zatrzymano przetwarzanie. Zapisano {processed_now} paragonów.")
            else:
                self._progress_label.value = f"Zakończono: {processed_now}/{total} plików."
                self._notify(f"Gotowe! Przetworzono {processed_now} paragonów.")
            self.page.update()

    # ------------------------------------------------------------------
    # Zakładka 2: Dashboard i Raport + Eksport
    # ------------------------------------------------------------------
    def _build_dashboard_tab(self) -> ft.Control:
        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=12,
            controls=[self._dashboard_content],
        )

    def _kpi_tile(self, title: str, value: str, subtitle: str, color: str) -> ft.Container:
        return ft.Container(
            col={"xs": 12, "sm": 6, "md": 3},
            padding=ft.Padding.all(14),
            border_radius=12,
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
            bgcolor=ft.Colors.SURFACE,
            content=ft.Column(
                spacing=4,
                controls=[
                    ft.Text(title, size=12, color=ft.Colors.GREY_700),
                    ft.Text(value, size=20, weight=ft.FontWeight.BOLD, color=color),
                    ft.Text(subtitle, size=11, color=ft.Colors.GREY_600),
                ],
            ),
        )

    def _refresh_dashboard(self) -> None:
        summary = compute_dashboard_data(self.receipts, self.date_start, self.date_end)

        export_bar = self._card(
            ft.Row(
                wrap=True,
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Text("Eksport raportu:", weight=ft.FontWeight.BOLD, size=14),
                    ft.FilledButton(
                        content="Excel (.xlsx)",
                        icon=ft.Icons.TABLE_CHART,
                        on_click=self._on_export_xlsx,
                    ),
                    ft.OutlinedButton(
                        content="Markdown (.md)",
                        icon=ft.Icons.DESCRIPTION,
                        on_click=self._on_export_md,
                    ),
                    ft.OutlinedButton(
                        content="CSV (.csv)",
                        icon=ft.Icons.GRID_ON,
                        on_click=self._on_export_csv,
                    ),
                ],
            )
        )

        kpi_row = ft.ResponsiveRow(
            spacing=10,
            run_spacing=10,
            controls=[
                self._kpi_tile(
                    "Łączna kwota",
                    _fmt_pln(summary.total_spend),
                    f"Okres: {summary.date_start.isoformat()} – {summary.date_end.isoformat()}",
                    ft.Colors.BLUE_700,
                ),
                self._kpi_tile(
                    "Liczba paragonów",
                    str(summary.included_count),
                    f"Wszystkich: {summary.total_files} · Do spr.: {summary.flagged_count}",
                    ft.Colors.INDIGO_700,
                ),
                self._kpi_tile(
                    "Średni koszyk",
                    _fmt_pln(summary.avg_basket),
                    "W ramach wybranego okresu",
                    ft.Colors.TEAL_700,
                ),
                self._kpi_tile(
                    "Rabaty sklepowe",
                    _fmt_pln(summary.total_discounts),
                    f"{summary.discount_rate_pct:.2f}% wartości brutto",
                    ft.Colors.GREEN_700,
                ),
            ],
        )

        charts_grid = ft.ResponsiveRow(
            spacing=12,
            run_spacing=12,
            controls=[
                ft.Container(
                    col={"xs": 12, "lg": 6},
                    content=self._card(
                        ft.Column(
                            spacing=8,
                            controls=[
                                ft.Text("Wydatki miesięczne", size=15, weight=ft.FontWeight.BOLD),
                                build_monthly_chart(summary.monthly_series),
                            ],
                        )
                    ),
                ),
                ft.Container(
                    col={"xs": 12, "lg": 6},
                    content=self._card(
                        ft.Column(
                            spacing=8,
                            controls=[
                                ft.Text("TOP 10 sklepów wg wydatków", size=15, weight=ft.FontWeight.BOLD),
                                build_top_stores_chart(summary.top_stores),
                            ],
                        )
                    ),
                ),
                ft.Container(
                    col={"xs": 12, "lg": 6},
                    content=self._card(
                        ft.Column(
                            spacing=8,
                            controls=[
                                ft.Text("Wydatki wg kategorii", size=15, weight=ft.FontWeight.BOLD),
                                build_categories_chart(summary.category_series),
                            ],
                        )
                    ),
                ),
                ft.Container(
                    col={"xs": 12, "lg": 6},
                    content=self._card(
                        ft.Column(
                            spacing=8,
                            controls=[
                                ft.Text("TOP 10 produktów (po normalizacji nazw)", size=15, weight=ft.FontWeight.BOLD),
                                ft.Column(
                                    spacing=6,
                                    controls=(
                                        [
                                            ft.Row(
                                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                                controls=[
                                                    ft.Text(
                                                        f"{i}. {p.name}",
                                                        size=12,
                                                        expand=True,
                                                        overflow=ft.TextOverflow.ELLIPSIS,
                                                    ),
                                                    ft.Text(
                                                        f"{p.occurrences}x · {_fmt_pln(p.total_pln)}",
                                                        size=12,
                                                        weight=ft.FontWeight.W_500,
                                                    ),
                                                ],
                                            )
                                            for i, p in enumerate(summary.top_products, start=1)
                                        ]
                                        if summary.top_products
                                        else [ft.Text("Brak pozycji w wybranym zakresie.", italic=True, color=ft.Colors.GREY_600)]
                                    ),
                                ),
                            ],
                        )
                    ),
                ),
            ],
        )

        tip_controls = [
            ft.Text(_strip_md_bold(line), size=13 if line.startswith(("1.", "2.", "3.")) else 12,
                    weight=ft.FontWeight.BOLD if line.startswith(("1.", "2.", "3.")) else ft.FontWeight.NORMAL)
            for line in summary.savings_tips
            if line.strip()
        ]
        tips_card = self._card(
            ft.Column(
                spacing=6,
                controls=[
                    ft.Text(
                        "3 dynamiczne wnioski oszczędnościowe (TOP 3 obszary pozamedyczne)",
                        size=15,
                        weight=ft.FontWeight.BOLD,
                    ),
                    *tip_controls,
                ],
            )
        )

        self._dashboard_content.controls = [export_bar, kpi_row, charts_grid, tips_card]

    async def _save_or_share_export(self, file_path: Path, mime_type: str) -> None:
        if _is_mobile_platform(self.page):
            try:
                await self.share_service.share_files(
                    [ft.ShareFile(path=str(file_path), name=file_path.name, mime_type=mime_type)],
                    title=f"Eksport: {file_path.name}",
                )
                self._notify(f"Udostępniono plik: {file_path.name}")
                return
            except Exception:
                pass

        try:
            saved_to = await self.file_picker.save_file(
                dialog_title=f"Zapisz {file_path.name}",
                file_name=file_path.name,
                src_bytes=file_path.read_bytes(),
            )
            if saved_to:
                self._notify(f"Zapisano plik: {saved_to}")
            else:
                self._notify(f"Zapisano w katalogu aplikacji: {file_path}")
        except Exception:
            self._notify(f"Zapisano w katalogu aplikacji: {file_path}")

    async def _on_export_xlsx(self, e: ft.ControlEvent) -> None:
        if not self.receipts:
            self._notify("Brak danych do eksportu. Najpierw przetwórz paragony.", is_error=True)
            return
        path = await asyncio.to_thread(
            export_excel,
            self.receipts,
            self.paths.exports_dir,
            date_start=self.date_start,
            date_end=self.date_end,
        )
        await self._save_or_share_export(
            path,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

    async def _on_export_md(self, e: ft.ControlEvent) -> None:
        if not self.receipts:
            self._notify("Brak danych do eksportu. Najpierw przetwórz paragony.", is_error=True)
            return
        path = await asyncio.to_thread(
            generate_markdown_report,
            self.receipts,
            self.paths.exports_dir,
            date_start=self.date_start,
            date_end=self.date_end,
            embed_png_charts=False,
        )
        await self._save_or_share_export(path, "text/markdown")

    async def _on_export_csv(self, e: ft.ControlEvent) -> None:
        if not self.receipts:
            self._notify("Brak danych do eksportu. Najpierw przetwórz paragony.", is_error=True)
            return
        paths = await asyncio.to_thread(
            export_csvs,
            self.receipts,
            self.paths.exports_dir,
            date_start=self.date_start,
            date_end=self.date_end,
        )
        if _is_mobile_platform(self.page):
            try:
                share_files = [
                    ft.ShareFile(
                        path=str(p),
                        name=p.name,
                        mime_type=mimetypes.guess_type(p.name)[0] or "text/csv",
                    )
                    for p in paths.values()
                ]
                await self.share_service.share_files(share_files, title="Eksport CSV")
                self._notify(f"Udostępniono 3 pliki CSV z {self.paths.exports_dir}")
                return
            except Exception:
                pass
        self._notify(f"Zapisano pliki CSV w: {self.paths.exports_dir}")

    # ------------------------------------------------------------------
    # Zakładka 3: Paragony i Anomalie
    # ------------------------------------------------------------------
    def _build_receipts_tab(self) -> ft.Control:
        mode_switch = ft.SegmentedButton(
            selected=["scope"],
            allow_multiple_selection=False,
            allow_empty_selection=False,
            segments=[
                ft.Segment(value="scope", label=ft.Text("W zakresie")),
                ft.Segment(value="anomalies", label=ft.Text("Anomalie / Do spr.")),
                ft.Segment(value="all", label=ft.Text("Wszystkie")),
            ],
            on_change=self._on_receipt_mode_change,
        )

        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=12,
            controls=[
                self._card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            mode_switch,
                            ft.Row(
                                wrap=True,
                                spacing=10,
                                controls=[self._search_field, self._store_filter_dd],
                            ),
                        ],
                    )
                ),
                self._receipts_list_col,
            ],
        )

    def _on_receipt_mode_change(self, e: ft.ControlEvent) -> None:
        sel = list(e.control.selected or ["scope"])
        self._receipt_filter_mode = sel[0]
        self._refresh_receipts_view()
        self.page.update()

    def _on_receipt_search_change(self, e: ft.ControlEvent) -> None:
        self._refresh_receipts_view()
        self.page.update()

    def _on_store_filter_change(self, e: ft.ControlEvent) -> None:
        self._refresh_receipts_view()
        self.page.update()

    def _refresh_receipts_view(self) -> None:
        stores = sorted({r.sklep for r in self.receipts})
        current_store = self._store_filter_dd.value or "__ALL__"
        self._store_filter_dd.options = [
            ft.dropdown.Option(key="__ALL__", text="Wszystkie sklepy"),
            *[ft.dropdown.Option(key=s, text=s) for s in stores],
        ]
        if current_store != "__ALL__" and current_store not in stores:
            self._store_filter_dd.value = "__ALL__"
            current_store = "__ALL__"

        query = (self._search_field.value or "").strip().casefold()
        filtered: list[ValidatedReceipt] = []
        for rec in self.receipts:
            if self._receipt_filter_mode == "scope" and not is_in_analysis_scope(rec, self.date_start, self.date_end):
                continue
            if self._receipt_filter_mode == "anomalies" and not (
                rec.do_sprawdzenia or not is_in_analysis_scope(rec, self.date_start, self.date_end)
            ):
                continue
            if current_store != "__ALL__" and rec.sklep != current_store:
                continue
            if query:
                haystack = " ".join([
                    rec.sklep,
                    rec.nazwa_pliku,
                    rec.data or "",
                    *[it.nazwa_produktu for it in rec.pozycje],
                ]).casefold()
                if query not in haystack:
                    continue
            filtered.append(rec)

        if not filtered:
            self._receipts_list_col.controls = [
                self._card(ft.Text("Brak paragonów pasujących do wybranych filtrów.", italic=True, color=ft.Colors.GREY_600))
            ]
            return

        tiles: list[ft.Control] = []
        for rec in filtered:
            is_ok = not rec.do_sprawdzenia
            badge_color = ft.Colors.GREEN_700 if is_ok else ft.Colors.ORANGE_800
            reasons_txt = "; ".join(rec.powod_sprawdzenia) if rec.powod_sprawdzenia else "OK"
            item_rows: list[ft.Control] = []
            if rec.powod_sprawdzenia:
                item_rows.append(
                    ft.Text(f"Powód weryfikacji: {reasons_txt}", size=12, color=ft.Colors.RED_700, weight=ft.FontWeight.W_500)
                )
            if rec.uwagi:
                item_rows.append(ft.Text(f"Uwagi: {rec.uwagi}", size=11, color=ft.Colors.GREY_700))
            for it in rec.pozycje:
                cat_label = CATEGORY_LABELS.get(it.kategoria, it.kategoria)
                rabat_txt = f" (rabat -{_fmt_pln(it.rabat)})" if it.rabat > 0 else ""
                item_rows.append(
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(
                                f"{it.nr_pozycji}. {it.nazwa_produktu} [{cat_label}] · {it.ilosc}×{_fmt_pln(it.cena_jednostkowa)}{rabat_txt}",
                                size=12,
                                expand=True,
                            ),
                            ft.Text(_fmt_pln(it.wartosc_koncowa), size=12, weight=ft.FontWeight.W_500),
                        ],
                    )
                )
            if not item_rows:
                item_rows.append(ft.Text("Brak odczytanych pozycji.", size=12, italic=True))

            tile = self._card(
                ft.ExpansionTile(
                    title=ft.Text(f"{rec.sklep} · {_fmt_pln(rec.suma_pln)}", weight=ft.FontWeight.BOLD, size=14),
                    subtitle=ft.Text(
                        f"{rec.data or 'brak daty'} · {rec.nazwa_pliku} · poz.: {len(rec.pozycje)}",
                        size=11,
                    ),
                    trailing=ft.Text(rec.status_walidacji, size=11, color=badge_color, weight=ft.FontWeight.BOLD),
                    controls_padding=ft.Padding.all(10),
                    controls=item_rows,
                ),
                padding=4,
            )
            tiles.append(tile)

        self._receipts_list_col.controls = tiles

    # ------------------------------------------------------------------
    # Zakładka 4: Ustawienia (BYOK)
    # ------------------------------------------------------------------
    def _build_settings_tab(self) -> ft.Control:
        preset_urls = ft.Row(
            wrap=True,
            spacing=8,
            controls=[
                ft.OutlinedButton(
                    content="Preset: OpenAI",
                    on_click=lambda _: self._apply_preset("openai", "gpt-4o-mini", "https://api.openai.com/v1"),
                ),
                ft.OutlinedButton(
                    content="Preset: OpenRouter",
                    on_click=lambda _: self._apply_preset("openai", "google/gemini-2.5-flash", "https://openrouter.ai/api/v1"),
                ),
                ft.OutlinedButton(
                    content="Preset: Ollama lokalnie",
                    on_click=lambda _: self._apply_preset("openai", "llava:latest", "http://localhost:11434/v1"),
                ),
                ft.OutlinedButton(
                    content="Preset: Gemini",
                    on_click=lambda _: self._apply_preset("gemini", "gemini-3.5-flash-lite", ""),
                ),
                ft.OutlinedButton(
                    content="Preset: Claude",
                    on_click=lambda _: self._apply_preset("anthropic", "claude-3-5-haiku-latest", "https://api.anthropic.com"),
                ),
            ],
        )

        return ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=12,
            controls=[
                self._card(
                    ft.Column(
                        spacing=12,
                        controls=[
                            ft.Text("Konfiguracja modelu LLM (BYOK)", size=16, weight=ft.FontWeight.BOLD),
                            ft.Text(
                                "Klucz API i ustawienia są zapisywane wyłącznie lokalnie w magazynie aplikacji na tym urządzeniu. "
                                "Nie są zapisywane w repozytorium ani dołączane do paczki builda.",
                                size=12,
                                color=ft.Colors.GREY_700,
                            ),
                            self._provider_dd,
                            self._api_key_field,
                            self._model_field,
                            self._base_url_field,
                            preset_urls,
                            ft.Row(
                                wrap=True,
                                spacing=10,
                                controls=[
                                    ft.FilledButton(
                                        content="Zapisz ustawienia",
                                        icon=ft.Icons.SAVE,
                                        on_click=self._on_save_settings,
                                    ),
                                    self._test_conn_btn,
                                    ft.TextButton(
                                        content="Wyczyść klucz",
                                        icon=ft.Icons.DELETE_OUTLINE,
                                        on_click=self._on_clear_api_key,
                                    ),
                                ],
                            ),
                            self._settings_status_text,
                        ],
                    )
                ),
                self._card(
                    ft.Column(
                        spacing=4,
                        controls=[
                            ft.Text("Ścieżki danych aplikacji", size=14, weight=ft.FontWeight.BOLD),
                            ft.Text(f"Dane: {self.paths.data_dir}", size=12),
                            ft.Text(f"Cache SHA-256: {self.paths.cache_dir}", size=12),
                            ft.Text(f"Eksporty: {self.paths.exports_dir}", size=12),
                        ],
                    )
                ),
            ],
        )

    def _apply_preset(self, provider: str, model: str, base_url: str) -> None:
        self._provider_dd.value = provider
        self._model_field.value = model
        self._base_url_field.value = base_url
        self.page.update()

    def _on_provider_changed(self, e: ft.ControlEvent) -> None:
        prov = (self._provider_dd.value or "gemini").strip().lower()
        if not (self._model_field.value or "").strip() or self._model_field.value in DEFAULT_MODELS.values():
            self._model_field.value = DEFAULT_MODELS.get(prov, DEFAULT_MODELS["gemini"])
        if not (self._base_url_field.value or "").strip() or self._base_url_field.value in DEFAULT_BASE_URLS.values():
            self._base_url_field.value = DEFAULT_BASE_URLS.get(prov, "")
        self.page.update()

    def _read_settings_form(self) -> LLMProviderConfig:
        prov = (self._provider_dd.value or "gemini").strip().lower()
        if prov not in ("gemini", "openai", "anthropic"):
            prov = "gemini"
        return LLMProviderConfig(
            provider=prov,  # type: ignore[arg-type]
            api_key=(self._api_key_field.value or "").strip(),
            model=(self._model_field.value or "").strip() or DEFAULT_MODELS[prov],
            base_url=(self._base_url_field.value or "").strip(),
        )

    async def _on_save_settings(self, e: ft.ControlEvent) -> None:
        cfg = self._read_settings_form()
        await self.storage.save_provider_config(cfg)
        self.provider_config = cfg
        self._settings_status_text.value = f"Zapisano ustawienia: {PROVIDER_LABELS[cfg.provider]} ({cfg.effective_model()})."
        self._settings_status_text.color = ft.Colors.GREEN_700
        self._notify("Zapisano konfigurację lokalnie.")
        self.page.update()

    async def _on_clear_api_key(self, e: ft.ControlEvent) -> None:
        await self.storage.clear_api_key()
        self._api_key_field.value = ""
        self.provider_config = self._read_settings_form()
        self._settings_status_text.value = "Usunięto klucz API z lokalnego magazynu."
        self._settings_status_text.color = ft.Colors.GREY_700
        self.page.update()

    async def _on_test_connection(self, e: ft.ControlEvent) -> None:
        cfg = self._read_settings_form()
        if not cfg.has_valid_credentials():
            self._settings_status_text.value = "Podaj klucz API (lub lokalny adres Ollama) i nazwę modelu."
            self._settings_status_text.color = ft.Colors.RED_700
            self.page.update()
            return

        self._test_conn_btn.disabled = True
        self._settings_status_text.value = f"Testowanie połączenia z {PROVIDER_LABELS[cfg.provider]} ({cfg.effective_model()})..."
        self._settings_status_text.color = ft.Colors.BLUE_700
        self.page.update()

        try:
            extractor = ReceiptExtractor(cache_dir=self.paths.cache_dir, provider_config=cfg)
            msg = await asyncio.to_thread(extractor.test_connection)
            self._settings_status_text.value = msg
            self._settings_status_text.color = ft.Colors.GREEN_700
        except Exception as exc:
            self._settings_status_text.value = f"Błąd połączenia: {type(exc).__name__}: {exc}"
            self._settings_status_text.color = ft.Colors.RED_700
        finally:
            self._test_conn_btn.disabled = False
            self.page.update()


async def mount_app(page: ft.Page) -> None:
    app = ParagonyApp(page)
    await app.initialize()
