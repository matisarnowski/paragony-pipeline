"""Rozwiązywanie wieloplatformowych katalogów danych aplikacji (FLET_APP_STORAGE_DATA)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME_WINDOWS = "ParagonyPipeline"
APP_DIR_NAME_POSIX = "paragony_pipeline"


def resolve_app_data_dir() -> Path:
    """Zwraca katalog trwałych danych aplikacji zgodny z Flet (Windows/Android/Linux/macOS)."""
    flet_data = os.getenv("FLET_APP_STORAGE_DATA", "").strip()
    if flet_data:
        return Path(flet_data).expanduser()

    try:
        if os.name == "nt":
            base = os.getenv("APPDATA", "").strip()
            root = Path(base) if base else (Path.home() / "AppData" / "Roaming")
            return root / APP_DIR_NAME_WINDOWS

        xdg_data = os.getenv("XDG_DATA_HOME", "").strip()
        root = Path(xdg_data) if xdg_data else (Path.home() / ".local" / "share")
        return root / APP_DIR_NAME_POSIX
    except Exception:
        flet_temp = os.getenv("FLET_APP_STORAGE_TEMP", "").strip()
        fallback_root = Path(flet_temp) if flet_temp else Path.cwd()
        return fallback_root / "app_data"


def resolve_app_temp_dir(data_dir: Path) -> Path:
    """Zwraca katalog plików tymczasowych (FLET_APP_STORAGE_TEMP lub podkatalog data_dir)."""
    flet_temp = os.getenv("FLET_APP_STORAGE_TEMP", "").strip()
    if flet_temp:
        return Path(flet_temp).expanduser()
    return data_dir / "temp"


@dataclass(frozen=True)
class AppStoragePaths:
    """Zestaw ścieżek roboczych aplikacji (bez żadnych sekretów ani plików źródłowych)."""

    data_dir: Path
    cache_dir: Path
    exports_dir: Path
    temp_dir: Path
    state_file: Path

    @classmethod
    def default(cls) -> "AppStoragePaths":
        data_dir = resolve_app_data_dir()
        return cls(
            data_dir=data_dir,
            cache_dir=data_dir / "cache",
            exports_dir=data_dir / "exports",
            temp_dir=resolve_app_temp_dir(data_dir),
            state_file=data_dir / "last_session.json",
        )

    def ensure_dirs(self) -> None:
        """Tworzy wszystkie wymagane katalogi aplikacji, jeśli jeszcze nie istnieją."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.temp_dir.mkdir(parents=True, exist_ok=True)
