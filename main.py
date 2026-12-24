"""Główny punkt wejścia z katalogu projektu: domyślnie uruchamia GUI Flet, z flagami CLI -> cli.py."""

from __future__ import annotations

import sys


def main() -> int:
    if len(sys.argv) > 1:
        from cli import main as cli_main

        return cli_main(sys.argv[1:])

    from src.main import run_app

    run_app()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
