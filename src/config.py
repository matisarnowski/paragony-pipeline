"""Konfiguracja i stałe pipeline'u paragonowego (BYOK, bez twardej zależności od .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".pdf"})

DATE_START: date = date(2026, 10, 1)
DATE_END: date = date(2026, 12, 10)

SUM_TOLERANCE: Decimal = Decimal("0.05")
PROMPT_VERSION: str = "v2"

ALLOWED_CATEGORIES: tuple[str, ...] = (
    "owoce_warzywa",
    "nabial_jaja",
    "pieczywo_sypkie",
    "napoje_kawa_herbata",
    "przekaski",
    "chemia_dom",
    "gastronomia",
    "zdrowie_uslugi",
    "apteka_leki",
    "odziez_dom_prezenty",
    "kultura_rozrywka",
    "inne",
)

CATEGORY_LABELS: dict[str, str] = {
    "owoce_warzywa": "Owoce i warzywa",
    "nabial_jaja": "Nabiał i jaja",
    "pieczywo_sypkie": "Pieczywo i produkty sypkie",
    "napoje_kawa_herbata": "Napoje, kawa i herbata",
    "przekaski": "Przekąski",
    "chemia_dom": "Chemia i artykuły domowe",
    "gastronomia": "Gastronomia",
    "zdrowie_uslugi": "Zdrowie i usługi",
    "apteka_leki": "Apteka i leki",
    "odziez_dom_prezenty": "Odzież, dom i prezenty",
    "kultura_rozrywka": "Kultura i rozrywka",
    "inne": "Inne",
}

FIXED_OR_MEDICAL_CATEGORIES: frozenset[str] = frozenset({"apteka_leki", "zdrowie_uslugi"})

API_KEY_PLACEHOLDER = "wklej_swoj_klucz_gemini_api_tutaj"

ProviderType = Literal["gemini", "openai", "anthropic"]

PROVIDER_LABELS: dict[str, str] = {
    "gemini": "Google Gemini",
    "openai": "OpenAI / OpenRouter / Ollama",
    "anthropic": "Anthropic (Claude)",
}

DEFAULT_MODELS: dict[str, str] = {
    "gemini": "gemini-3.5-flash-lite",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-3-5-haiku-latest",
}

DEFAULT_BASE_URLS: dict[str, str] = {
    "gemini": "",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}


def _resolve_path(base_dir: Path, raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else (base_dir / path).resolve()


def _load_optional_dotenv(env_path: Path) -> None:
    """Ładuje opcjonalny plik .env wyłącznie gdy python-dotenv jest zainstalowany (tryb CLI)."""
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(env_path, override=False)


def current_quarter_range(today: date | None = None) -> tuple[date, date]:
    """Zwraca zakres dat (pierwszy dzień, ostatni dzień) dla bieżącego kwartału."""
    ref = today or date.today()
    q_start_month = ((ref.month - 1) // 3) * 3 + 1
    q_start = date(ref.year, q_start_month, 1)
    if q_start_month == 10:
        q_end = date(ref.year, 12, 31)
    else:
        next_q = date(ref.year, q_start_month + 3, 1)
        from datetime import timedelta

        q_end = next_q - timedelta(days=1)
    return q_start, q_end


def current_month_range(today: date | None = None) -> tuple[date, date]:
    """Zwraca zakres dat (pierwszy dzień, ostatni dzień) dla bieżącego miesiąca."""
    ref = today or date.today()
    m_start = date(ref.year, ref.month, 1)
    if ref.month == 12:
        m_end = date(ref.year, 12, 31)
    else:
        from datetime import timedelta

        m_end = date(ref.year, ref.month + 1, 1) - timedelta(days=1)
    return m_start, m_end


@dataclass(frozen=True)
class LLMProviderConfig:
    """Konfiguracja dostawcy modelu multimodalnego (BYOK — przechowywana lokalnie po stronie klienta)."""

    provider: ProviderType = "gemini"
    api_key: str = ""
    model: str = DEFAULT_MODELS["gemini"]
    base_url: str = ""
    api_delay_seconds: float = 0.3

    def normalized_provider(self) -> ProviderType:
        p = (self.provider or "gemini").strip().lower()
        if p in ("gemini", "openai", "anthropic"):
            return p  # type: ignore[return-value]
        return "gemini"

    def effective_model(self) -> str:
        model = (self.model or "").strip()
        if model:
            return model
        return DEFAULT_MODELS.get(self.normalized_provider(), DEFAULT_MODELS["gemini"])

    def effective_base_url(self) -> str:
        return (self.base_url or "").strip()

    def is_local_endpoint(self) -> bool:
        """Sprawdza, czy endpoint OpenAI-compatible wskazuje na lokalny serwer (np. Ollama)."""
        if self.normalized_provider() != "openai":
            return False
        base = self.effective_base_url().lower()
        if not base:
            return False
        local_markers = (
            "localhost",
            "127.0.0.1",
            "10.0.2.2",
            "0.0.0.0",
            "http://192.168.",
            "https://192.168.",
            "http://10.",
            "https://10.",
            ".local",
        )
        return any(marker in base for marker in local_markers)

    def has_valid_credentials(self) -> bool:
        """Zwraca True, gdy konfiguracja pozwala wykonać zapytanie do wybranego dostawcy."""
        if not self.effective_model():
            return False
        if self.is_local_endpoint():
            return True
        key = (self.api_key or "").strip()
        return bool(key and key != API_KEY_PLACEHOLDER)


@dataclass(frozen=True)
class Settings:
    """Ustawienia uruchomieniowe pipeline'u dla trybu CLI i kompatybilności wstecznej."""

    base_dir: Path
    input_dir: Path
    cache_dir: Path
    output_dir: Path
    gemini_api_key: str
    gemini_model: str
    api_delay_seconds: float
    provider: ProviderType = "gemini"
    base_url: str = ""

    @classmethod
    def from_env(
        cls,
        base_dir: Path | None = None,
        input_dir_override: Path | str | None = None,
    ) -> "Settings":
        root = (base_dir or Path(__file__).resolve().parent.parent).resolve()
        _load_optional_dotenv(root / ".env")

        raw_input = str(input_dir_override) if input_dir_override else os.getenv("INPUT_DIR", "./paragony")
        raw_cache = os.getenv("CACHE_DIR", "./cache")
        raw_output = os.getenv("OUTPUT_DIR", "./output")

        delay_raw = os.getenv("API_DELAY_SECONDS", "0.5").strip()
        try:
            delay = max(0.0, float(delay_raw))
        except ValueError:
            delay = 0.5

        provider_raw = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
        provider: ProviderType = (
            provider_raw if provider_raw in ("gemini", "openai", "anthropic") else "gemini"  # type: ignore[assignment]
        )

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if provider == "openai":
            api_key = os.getenv("OPENAI_API_KEY", api_key).strip()
        elif provider == "anthropic":
            api_key = os.getenv("ANTHROPIC_API_KEY", api_key).strip()

        model_default = DEFAULT_MODELS.get(provider, DEFAULT_MODELS["gemini"])
        model = (
            os.getenv("LLM_MODEL", "").strip()
            or os.getenv("GEMINI_MODEL", "").strip()
            or model_default
        )
        base_url = os.getenv("LLM_BASE_URL", "").strip()

        return cls(
            base_dir=root,
            input_dir=_resolve_path(root, raw_input),
            cache_dir=_resolve_path(root, raw_cache),
            output_dir=_resolve_path(root, raw_output),
            gemini_api_key=api_key,
            gemini_model=model,
            api_delay_seconds=delay,
            provider=provider,
            base_url=base_url,
        )

    def to_provider_config(self) -> LLMProviderConfig:
        return LLMProviderConfig(
            provider=self.provider,
            api_key=self.gemini_api_key,
            model=self.gemini_model,
            base_url=self.base_url,
            api_delay_seconds=self.api_delay_seconds,
        )

    def has_valid_api_key(self) -> bool:
        return self.to_provider_config().has_valid_credentials()
