"""Lokalny zapis i odczyt konfiguracji BYOK w `ft.SharedPreferences` / `page.client_storage`."""

from __future__ import annotations

import inspect
from datetime import date
from typing import Any, Optional

from ..config import (
    DEFAULT_MODELS,
    LLMProviderConfig,
    ProviderType,
    current_quarter_range,
)

KEY_PREFIX = "paragony_pipeline."
KEY_PROVIDER = f"{KEY_PREFIX}provider"
KEY_API_KEY = f"{KEY_PREFIX}api_key"
KEY_MODEL = f"{KEY_PREFIX}model"
KEY_BASE_URL = f"{KEY_PREFIX}base_url"
KEY_DATE_START = f"{KEY_PREFIX}date_start"
KEY_DATE_END = f"{KEY_PREFIX}date_end"


class ClientStorageManager:
    """Adapter obsługujący `ft.SharedPreferences` (Flet 1.1+) oraz `page.client_storage`."""

    def __init__(self, page: Any = None, prefs: Any = None) -> None:
        self._page = page
        self._prefs = prefs
        self._legacy = getattr(page, "client_storage", None) if page is not None else None

        if self._prefs is None and self._legacy is None:
            import flet as ft

            if hasattr(ft, "SharedPreferences"):
                self._prefs = ft.SharedPreferences()
                if page is not None and hasattr(page, "services"):
                    try:
                        if self._prefs not in page.services:
                            page.services.append(self._prefs)
                    except Exception:
                        pass

    async def _get(self, key: str) -> Optional[Any]:
        if self._legacy is not None:
            val = self._legacy.get(key)
            if inspect.isawaitable(val):
                return await val
            return val
        if self._prefs is not None:
            val = self._prefs.get(key)
            if inspect.isawaitable(val):
                return await val
            return val
        return None

    async def _set(self, key: str, value: Any) -> None:
        if self._legacy is not None:
            res = self._legacy.set(key, value)
            if inspect.isawaitable(res):
                await res
            return
        if self._prefs is not None:
            res = self._prefs.set(key, value)
            if inspect.isawaitable(res):
                await res

    async def _remove(self, key: str) -> None:
        if self._legacy is not None:
            res = self._legacy.remove(key)
            if inspect.isawaitable(res):
                await res
            return
        if self._prefs is not None:
            res = self._prefs.remove(key)
            if inspect.isawaitable(res):
                await res

    async def load_provider_config(self) -> LLMProviderConfig:
        raw_provider = str((await self._get(KEY_PROVIDER)) or "gemini").strip().lower()
        provider: ProviderType = (
            raw_provider if raw_provider in ("gemini", "openai", "anthropic") else "gemini"  # type: ignore[assignment]
        )
        api_key = str((await self._get(KEY_API_KEY)) or "").strip()
        model = str((await self._get(KEY_MODEL)) or DEFAULT_MODELS[provider]).strip()
        base_url = str((await self._get(KEY_BASE_URL)) or "").strip()
        return LLMProviderConfig(
            provider=provider,
            api_key=api_key,
            model=model or DEFAULT_MODELS[provider],
            base_url=base_url,
        )

    async def save_provider_config(self, config: LLMProviderConfig) -> None:
        await self._set(KEY_PROVIDER, config.normalized_provider())
        await self._set(KEY_API_KEY, (config.api_key or "").strip())
        await self._set(KEY_MODEL, config.effective_model())
        await self._set(KEY_BASE_URL, config.effective_base_url())

    async def clear_api_key(self) -> None:
        await self._remove(KEY_API_KEY)

    async def load_date_filter(self) -> tuple[date, date]:
        default_start, default_end = current_quarter_range()
        raw_start = await self._get(KEY_DATE_START)
        raw_end = await self._get(KEY_DATE_END)
        try:
            d_start = date.fromisoformat(str(raw_start)) if raw_start else default_start
            d_end = date.fromisoformat(str(raw_end)) if raw_end else default_end
            if d_end < d_start:
                return default_start, default_end
            return d_start, d_end
        except ValueError:
            return default_start, default_end

    async def save_date_filter(self, date_start: date, date_end: date) -> None:
        await self._set(KEY_DATE_START, date_start.isoformat())
        await self._set(KEY_DATE_END, date_end.isoformat())
