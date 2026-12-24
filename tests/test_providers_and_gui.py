"""Testy warstwy wielodostawcowej LLM, BYOK storage, ścieżek aplikacji, wykresów Flet i pyproject.toml."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import tomllib
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import flet as ft
import flet_charts as fch
import httpx
import pytest

from src.config import LLMProviderConfig, Settings
from src.excel_exporter import export_excel
from src.exporter import export_csvs
from src.extractor import CancelledExtractionError, ReceiptExtractor
from src.providers import AnthropicProvider, OpenAICompatibleProvider, create_vision_provider
from src.report import generate_markdown_report
from src.schemas import ExtractedItem, ExtractedReceipt
from src.storage_paths import AppStoragePaths, resolve_app_data_dir
from src.ui.analytics import compute_dashboard_data
from src.ui.charts_flet import (
    build_categories_chart,
    build_monthly_chart,
    build_top_stores_chart,
)
from src.ui.client_storage import ClientStorageManager
from src.ui.session_store import load_session_receipts, save_session_receipts
from src.validator import revalidate_date_range, validate_receipt

MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc```\x00\x00"
    b"\x00\x04\x00\x01\xf6\x178U\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _sample_receipt_dict(sklep: str = "Netto", data: str = "2026-11-12", suma: float = 12.50) -> dict[str, object]:
    return {
        "data": data,
        "sklep": sklep,
        "pozycje": [
            {
                "nazwa_produktu": "C_BANANY LUZ",
                "kategoria": "owoce_warzywa",
                "ilosc": 2.0,
                "cena_jednostkowa": 6.25,
                "rabat": 0.0,
                "wartosc_koncowa": suma,
            }
        ],
        "rabaty_ogolne": 0.0,
        "suma_pln": suma,
        "czytelny": True,
        "uwagi": "",
    }


def test_app_storage_paths_uses_flet_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "flet_data"
    monkeypatch.setenv("FLET_APP_STORAGE_DATA", str(target))
    assert resolve_app_data_dir() == target

    paths = AppStoragePaths.default()
    paths.ensure_dirs()
    assert paths.cache_dir == target / "cache"
    assert paths.exports_dir == target / "exports"
    assert paths.cache_dir.is_dir()
    assert paths.exports_dir.is_dir()


def test_settings_and_provider_config_work_without_dotenv(tmp_path: Path) -> None:
    # Brak pliku .env nie może rzucać błędu
    s = Settings.from_env(base_dir=tmp_path)
    assert s.base_dir == tmp_path.resolve()

    ollama_cfg = LLMProviderConfig(
        provider="openai",
        api_key="",
        model="llava:latest",
        base_url="http://localhost:11434/v1",
    )
    assert ollama_cfg.is_local_endpoint() is True
    assert ollama_cfg.has_valid_credentials() is True

    cloud_cfg_no_key = LLMProviderConfig(
        provider="openai",
        api_key="",
        model="gpt-4o-mini",
        base_url="https://api.openai.com/v1",
    )
    assert cloud_cfg_no_key.is_local_endpoint() is False
    assert cloud_cfg_no_key.has_valid_credentials() is False


def test_openai_compatible_and_ollama_provider(tmp_path: Path) -> None:
    img_path = tmp_path / "paragon.png"
    img_path.write_bytes(MINIMAL_PNG)

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["referer"] = request.headers.get("HTTP-Referer")
        body = json.loads(request.content.decode("utf-8"))
        if "Odpowiedz jednym" in str(body["messages"]):
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        fenced = "```json\n" + json.dumps(_sample_receipt_dict("Lidl")) + "\n```"
        return httpx.Response(200, json={"choices": [{"message": {"content": fenced}}]})

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMProviderConfig(
        provider="openai",
        api_key="dummy-openrouter-key",
        model="google/gemini-2.5-flash",
        base_url="https://openrouter.ai/api/v1",
    )
    provider = OpenAICompatibleProvider(cfg, http_client=mock_client)
    assert "OK" in provider.test_connection()
    assert captured["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert captured["auth"] == "Bearer dummy-openrouter-key"
    assert captured["referer"] is not None

    rec = provider.extract_receipt(img_path, "Prompt testowy")
    assert rec.sklep == "Lidl"
    assert rec.suma_pln == 12.50

    # Ollama bez klucza API
    ollama_cfg = LLMProviderConfig(
        provider="openai",
        api_key="",
        model="llava:latest",
        base_url="http://localhost:11434/v1",
    )
    ollama_provider = OpenAICompatibleProvider(ollama_cfg, http_client=mock_client)
    assert "llava:latest" in ollama_provider.test_connection()
    assert captured["auth"] == "Bearer ollama"


def test_anthropic_provider_tool_use_and_connection(tmp_path: Path) -> None:
    img_path = tmp_path / "claude.png"
    img_path.write_bytes(MINIMAL_PNG)

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["api_key"] = request.headers.get("x-api-key")
        body = json.loads(request.content.decode("utf-8"))
        if body.get("tools"):
            return httpx.Response(
                200,
                json={
                    "content": [
                        {
                            "type": "tool_use",
                            "name": "record_receipt",
                            "input": _sample_receipt_dict("Biedronka"),
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"content": [{"type": "text", "text": "OK"}]})

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    cfg = LLMProviderConfig(
        provider="anthropic",
        api_key="dummy-anthropic-key",
        model="claude-3-5-haiku-latest",
        base_url="https://api.anthropic.com",
    )
    provider = AnthropicProvider(cfg, http_client=mock_client)
    assert "OK" in provider.test_connection()
    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    assert captured["api_key"] == "dummy-anthropic-key"

    rec = provider.extract_receipt(img_path, "Prompt testowy")
    assert rec.sklep == "Biedronka"
    assert rec.suma_pln == 12.50

    assert isinstance(create_vision_provider(cfg), AnthropicProvider)


def test_extractor_cancel_event_and_custom_cache_dir(tmp_path: Path) -> None:
    img_path = tmp_path / "sample.png"
    img_path.write_bytes(MINIMAL_PNG)
    cache_dir = tmp_path / "app_data" / "cache"

    cancel_ev = threading.Event()
    cancel_ev.set()

    fake_provider = SimpleNamespace(
        extract_receipt=lambda *args, **kwargs: ExtractedReceipt.model_validate(_sample_receipt_dict()),
        test_connection=lambda: "OK",
    )
    extractor = ReceiptExtractor(
        cache_dir=cache_dir,
        provider_config=LLMProviderConfig(provider="gemini", api_key="k", model="m"),
        provider=fake_provider,  # type: ignore[arg-type]
    )
    with pytest.raises(CancelledExtractionError):
        extractor.extract(img_path, cancel_event=cancel_ev)
    assert extractor.count_cached_files() == 0

    # Bez cancel_event zapisuje do przekazanego cache_dir
    res = extractor.extract(img_path)
    assert res.from_cache is False
    assert extractor.count_cached_files() == 1
    res2 = extractor.extract(img_path)
    assert res2.from_cache is True


def test_client_storage_manager_byok_persistence() -> None:
    store: dict[str, object] = {}

    class FakePrefs:
        async def get(self, key: str):
            return store.get(key)

        async def set(self, key: str, value: object):
            store[key] = value

        async def remove(self, key: str):
            store.pop(key, None)

    async def _run() -> None:
        mgr = ClientStorageManager(prefs=FakePrefs())
        cfg = LLMProviderConfig(
            provider="openai",
            api_key="secret-123",
            model="gpt-4o-mini",
            base_url="https://api.openai.com/v1",
        )
        await mgr.save_provider_config(cfg)
        loaded = await mgr.load_provider_config()
        assert loaded.provider == "openai"
        assert loaded.api_key == "secret-123"
        assert loaded.model == "gpt-4o-mini"
        assert loaded.base_url == "https://api.openai.com/v1"

        await mgr.save_date_filter(date(2026, 10, 1), date(2026, 12, 10))
        d_s, d_e = await mgr.load_date_filter()
        assert (d_s, d_e) == (date(2026, 10, 1), date(2026, 12, 10))

        await mgr.clear_api_key()
        loaded2 = await mgr.load_provider_config()
        assert loaded2.api_key == ""

    asyncio.run(_run())


def test_dynamic_date_filter_flet_charts_and_session_store(tmp_path: Path) -> None:
    r_oct = validate_receipt(
        ExtractedReceipt(
            data="2026-10-15",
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
        "oct.jpg",
        "h1",
        z_cache=True,
        date_start=date(2026, 10, 1),
        date_end=date(2026, 12, 31),
    )
    r_nov = validate_receipt(
        ExtractedReceipt(
            data="2026-11-10",
            sklep="Pizzeria Bella",
            pozycje=[
                ExtractedItem(
                    nazwa_produktu="PIZZA",
                    kategoria="gastronomia",
                    ilosc=1.0,
                    cena_jednostkowa=45.00,
                    rabat=0.0,
                    wartosc_koncowa=45.00,
                )
            ],
            suma_pln=45.00,
            czytelny=True,
        ),
        "nov.jpg",
        "h2",
        z_cache=True,
        date_start=date(2026, 10, 1),
        date_end=date(2026, 12, 31),
    )

    state_file = tmp_path / "last_session.json"
    save_session_receipts(state_file, [r_oct, r_nov])
    restored = load_session_receipts(state_file)
    assert len(restored) == 2
    assert restored[0].pozycje[0].nazwa_produktu == "BANANY LUZ"

    # Zawężenie zakresu dat wyłącznie do listopada wyklucza październik bez ponownego API
    revalidate_date_range(restored, date(2026, 11, 1), date(2026, 11, 30))
    dash = compute_dashboard_data(restored, date(2026, 11, 1), date(2026, 11, 30))
    assert dash.total_spend == Decimal("45.00")
    assert dash.included_count == 1
    assert dash.flagged_count == 1

    # Wykresy natywne Fleta budują się bez matplotlib
    c_m = build_monthly_chart(dash.monthly_series)
    c_c = build_categories_chart(dash.category_series)
    c_s = build_top_stores_chart(dash.top_stores)
    assert isinstance(c_m, fch.BarChart)
    assert isinstance(c_c, ft.Column)
    assert isinstance(c_s, ft.Column)

    # Eksporty z GUI (bez linków PNG)
    out = tmp_path / "exports"
    md_path = generate_markdown_report(
        restored,
        out,
        date_start=date(2026, 11, 1),
        date_end=date(2026, 11, 30),
        embed_png_charts=False,
    )
    md = md_path.read_text(encoding="utf-8")
    assert "45.00 PLN" in md
    assert "wykresy/01_wydatki_miesieczne.png" not in md

    xlsx_path = export_excel(restored, out, date_start=date(2026, 11, 1), date_end=date(2026, 11, 30))
    assert xlsx_path.is_file()
    csvs = export_csvs(restored, out, date_start=date(2026, 11, 1), date_end=date(2026, 11, 30))
    assert all(p.is_file() for p in csvs.values())


def test_pyproject_toml_android_compatibility_and_flet_config() -> None:
    pyproject_path = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))

    deps_lower = " ".join(data["project"]["dependencies"]).lower()
    assert "flet>=" in deps_lower
    assert "flet-charts>=" in deps_lower
    assert "httpx>=" in deps_lower
    assert "openpyxl>=" in deps_lower
    # Ciężkie pakiety C/C++ nie mogą być w głównych zależnościach builda Android APK
    assert "matplotlib" not in deps_lower
    assert "pymupdf" not in deps_lower

    opt_cli = " ".join(data["project"]["optional-dependencies"]["cli"]).lower()
    assert "matplotlib" in opt_cli
    assert data["tool"]["flet"]["app"]["path"] == "src"


def test_src_main_bootstrap_works_as_packaged_app_zip() -> None:
    src_dir = Path(__file__).resolve().parent.parent / "src"
    proc = subprocess.run(
        [sys.executable, "-c", "import main; assert callable(main.run_app)"],
        cwd=str(src_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
