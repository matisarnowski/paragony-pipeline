"""Zachowany tryb CLI pipeline'u do wsadowego przetwarzania paragonów z dysku."""

from __future__ import annotations

import argparse
import sys
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from src.config import SUPPORTED_EXTENSIONS, Settings
from src.excel_exporter import export_excel
from src.exporter import export_csvs
from src.extractor import (
    DailyQuotaExhaustedError,
    MissingApiKeyError,
    ReceiptExtractor,
    compute_file_sha256,
)
from src.report import generate_markdown_report
from src.schemas import ExtractedReceipt, ValidatedReceipt
from src.validator import flag_potential_duplicates, validate_receipt


def discover_receipt_files(input_dir: Path) -> list[Path]:
    """Zwraca posortowaną listę obsługiwanych plików paragonów w katalogu wejściowym."""
    if not input_dir.exists():
        return []
    files = [
        p
        for p in input_dir.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    return sorted(files, key=lambda p: p.name.casefold())


def select_sample_files(files: list[Path], sample_size: int) -> list[Path]:
    """Wybiera deterministyczną próbkę N plików, starając się pokryć różne formaty (PDF, PNG, JPG)."""
    if sample_size <= 0:
        return []
    if sample_size >= len(files):
        return list(files)

    by_group: dict[str, list[Path]] = defaultdict(list)
    for f in files:
        ext = f.suffix.lower()
        group = ".jpg" if ext in {".jpg", ".jpeg"} else ext
        by_group[group].append(f)

    preferred_order = [".pdf", ".png", ".jpg"]
    selected: list[Path] = []
    seen: set[Path] = set()

    round_idx = 0
    while len(selected) < sample_size:
        added_in_round = False
        for grp in preferred_order:
            candidates = by_group.get(grp, [])
            if round_idx < len(candidates):
                cand = candidates[round_idx]
                if cand not in seen:
                    selected.append(cand)
                    seen.add(cand)
                    added_in_round = True
                    if len(selected) == sample_size:
                        break
        if not added_in_round:
            break
        round_idx += 1

    return selected


def _configure_stdio() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CLI pipeline'u do ekstrakcji, walidacji i raportowania paragonów (PNG, JPG, PDF)."
    )
    parser.add_argument("--cli", action="store_true", help="Wymuś tryb CLI zamiast uruchamiania GUI Flet.")
    parser.add_argument("--input-dir", type=Path, default=None, help="Katalog z paragonami.")
    parser.add_argument("--sample", type=int, default=None, help="Przetwórz próbkę N zróżnicowanych plików.")
    parser.add_argument("--limit", type=int, default=None, help="Przetwórz pierwsze N plików alfabetycznie.")
    parser.add_argument("--files", nargs="+", default=None, help="Przetwórz wyłącznie wskazane nazwy plików.")
    parser.add_argument("--force", action="store_true", help="Ignoruj cache SHA-256 i wymuś API.")
    parser.add_argument("--dry-run", action="store_true", help="Pokaż wybrane pliki i status cache bez API.")
    parser.add_argument("--no-report", action="store_true", help="Pomiń generowanie raportów i wykresów.")
    parser.add_argument("--workers", type=int, default=4, help="Liczba równoległych wątków API (domyślnie 4).")
    return parser.parse_args(argv)


def _print_validation_summary(receipts: list[ValidatedReceipt]) -> None:
    print("\n=== WYNIK WALIDACJI ===")
    header = (
        f"{'Plik':<42} | {'Źródło':<6} | {'Data':<10} | {'Sklep':<12} | "
        f"{'Poz.':>4} | {'Suma poz.':>9} | {'SUMA PLN':>9} | {'Różnica':>8} | {'Status'}"
    )
    print(header)
    print("-" * len(header))
    for rec in receipts:
        src = "CACHE" if rec.z_cache else "API"
        s_pln = f"{rec.suma_pln:.2f}" if rec.suma_pln is not None else "-"
        diff = f"{rec.roznica_pln:+.2f}" if rec.roznica_pln is not None else "-"
        name = rec.nazwa_pliku if len(rec.nazwa_pliku) <= 42 else rec.nazwa_pliku[:39] + "..."
        reasons = f" ({'; '.join(rec.powod_sprawdzenia)})" if rec.powod_sprawdzenia else ""
        print(
            f"{name:<42} | {src:<6} | {rec.data or '-':<10} | {rec.sklep[:12]:<12} | "
            f"{len(rec.pozycje):>4} | {rec.suma_pozycji_pln:>9.2f} | {s_pln:>9} | {diff:>8} | {rec.status_walidacji}{reasons}"
        )


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = parse_args(argv)
    settings = Settings.from_env(input_dir_override=args.input_dir)

    all_files = discover_receipt_files(settings.input_dir)
    if not all_files:
        print(f"Brak obsługiwanych plików w katalogu: {settings.input_dir}", file=sys.stderr)
        return 1

    if args.files:
        wanted = set(args.files)
        selected_files = [f for f in all_files if f.name in wanted]
        missing = wanted - {f.name for f in selected_files}
        if missing:
            print(f"Nie znaleziono wskazanych plików: {', '.join(sorted(missing))}", file=sys.stderr)
            return 1
    elif args.sample is not None:
        selected_files = select_sample_files(all_files, args.sample)
    elif args.limit is not None:
        selected_files = all_files[: max(0, args.limit)]
    else:
        selected_files = all_files

    extractor = ReceiptExtractor(settings)

    if args.dry_run:
        print(f"Katalog wejściowy: {settings.input_dir}")
        print(f"Wszystkich plików: {len(all_files)} | Wybranych: {len(selected_files)}")
        for idx, path in enumerate(selected_files, start=1):
            f_hash = compute_file_sha256(path)
            status = "HIT" if (not args.force and extractor.has_cache(f_hash)) else "MISS"
            print(f"  {idx:>2}. [{path.suffix.lower():>4}] {path.name} (cache={status}, sha256={f_hash[:12]}...)")
        return 0

    needs_api = args.force or any(
        not extractor.has_cache(compute_file_sha256(p)) for p in selected_files
    )
    if needs_api:
        if not settings.has_valid_api_key():
            print(
                "BŁĄD: Wybrane pliki wymagają wywołania API, ale brak poprawnego klucza API.\n"
                "Ustaw klucz w zmiennych środowiskowych / .env albo uruchom aplikację GUI (python app.py).",
                file=sys.stderr,
            )
            return 2
        extractor.warmup_client()

    total = len(selected_files)
    workers = max(1, min(args.workers, total))
    results_by_idx: list[ValidatedReceipt | None] = [None] * total
    progress_lock = threading.Lock()
    stop_event = threading.Event()
    completed_count = 0

    def _process_one(idx: int, path: Path) -> tuple[int, ValidatedReceipt] | None:
        nonlocal completed_count
        file_hash = compute_file_sha256(path)
        if stop_event.is_set() and not (not args.force and extractor.has_cache(file_hash)):
            return None
        try:
            res = extractor.extract(path, force=args.force, cancel_event=stop_event)
            rec = validate_receipt(
                raw=res.receipt,
                filename=path.name,
                file_hash=res.file_hash,
                z_cache=res.from_cache,
            )
        except (MissingApiKeyError, DailyQuotaExhaustedError):
            stop_event.set()
            raise
        except Exception as exc:
            err_msg = f"Błąd przetwarzania API: {type(exc).__name__}: {exc}"
            fallback = ExtractedReceipt(
                data=None,
                sklep="Nieznany",
                pozycje=[],
                suma_pln=None,
                czytelny=False,
                uwagi=err_msg[:300],
            )
            rec = validate_receipt(
                raw=fallback,
                filename=path.name,
                file_hash=file_hash,
                z_cache=False,
            )
        with progress_lock:
            completed_count += 1
            src = "CACHE" if rec.z_cache else "API"
            print(
                f"[{completed_count}/{total}] ({src}) {path.name} -> {rec.sklep} | "
                f"{rec.data or '-'} | {rec.status_walidacji}",
                flush=True,
            )
        return idx, rec

    def _handle_quota_stop(exc: DailyQuotaExhaustedError) -> int:
        cached_now = sum(1 for p in selected_files if extractor.has_cache(compute_file_sha256(p)))
        print(
            f"\nBŁĄD LIMITU DZIENNEGO API ({settings.gemini_model}): {exc}\n"
            f"Przerwano wysyłanie kolejnych zapytań. W {settings.cache_dir} zapisano dotąd {cached_now}/{total} plików.",
            file=sys.stderr,
        )
        return 3

    if workers == 1:
        for idx, path in enumerate(selected_files):
            try:
                item = _process_one(idx, path)
            except MissingApiKeyError as exc:
                print(f"BŁĄD: {exc}", file=sys.stderr)
                return 2
            except DailyQuotaExhaustedError as exc:
                return _handle_quota_stop(exc)
            if item is not None:
                i, rec = item
                results_by_idx[i] = rec
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(_process_one, idx, path): idx
                for idx, path in enumerate(selected_files)
            }
            for fut in as_completed(futures):
                try:
                    item = fut.result()
                except MissingApiKeyError as exc:
                    print(f"BŁĄD: {exc}", file=sys.stderr)
                    return 2
                except DailyQuotaExhaustedError as exc:
                    for pending in futures:
                        pending.cancel()
                    return _handle_quota_stop(exc)
                if item is not None:
                    i, rec = item
                    results_by_idx[i] = rec

    validated: list[ValidatedReceipt] = [r for r in results_by_idx if r is not None]
    flag_potential_duplicates(validated)
    csv_paths = export_csvs(validated, settings.output_dir)

    report_path = None
    chart_paths: dict[str, Path] = {}
    excel_path = None
    if not args.no_report:
        has_png_charts = False
        try:
            from src.charts import generate_charts

            chart_paths = generate_charts(validated, settings.output_dir)
            has_png_charts = True
        except ImportError:
            print("Uwaga: matplotlib nie jest zainstalowany — pomijam wykresy PNG (zainstaluj extra [cli]).")
        excel_path = export_excel(validated, settings.output_dir)
        report_path = generate_markdown_report(
            validated,
            settings.output_dir,
            embed_png_charts=has_png_charts,
        )

    _print_validation_summary(validated)

    ok_count = sum(1 for r in validated if not r.do_sprawdzenia)
    flagged_count = len(validated) - ok_count
    cache_count = sum(1 for r in validated if r.z_cache)
    print(
        f"\nPodsumowanie: przetworzono={len(validated)}, OK={ok_count}, "
        f"do_sprawdzenia={flagged_count}, z_cache={cache_count}"
    )
    print(f"CSV paragony:       {csv_paths['paragony']}")
    print(f"CSV pozycje:        {csv_paths['pozycje']}")
    print(f"CSV do sprawdzenia: {csv_paths['do_sprawdzenia']}")
    if report_path:
        print(f"Raport Markdown:    {report_path}")
    if excel_path:
        print(f"Raport Excel:       {excel_path}")
    if chart_paths:
        print(f"Wykresy PNG:        {len(chart_paths)} pliki w {settings.output_dir / 'wykresy'}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
