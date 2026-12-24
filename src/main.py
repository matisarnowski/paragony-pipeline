"""Główny punkt wejścia aplikacji Flet (używany przez `flet run`, `flet build windows` i `flet build apk`)."""

from __future__ import annotations

import sys
import types
from pathlib import Path


def _ensure_src_package() -> None:
    """Rejestruje katalog `src/` jako pakiet `src`, gdy Flet pakuje jego zawartość na top-level."""
    try:
        import src  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    here = Path(__file__).resolve().parent
    pkg = types.ModuleType("src")
    pkg.__path__ = [str(here)]
    pkg.__package__ = "src"
    sys.modules["src"] = pkg
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))


_ensure_src_package()

import flet as ft  # noqa: E402
from src.ui.app_view import mount_app  # noqa: E402


async def main(page: ft.Page) -> None:
    await mount_app(page)


def run_app() -> None:
    ft.run(main)


if __name__ == "__main__":
    run_app()
