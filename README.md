# Paragony Pipeline

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flet 1.1+](https://img.shields.io/badge/Flet-1.1%2B-5B4FE9)](https://flet.dev/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Platforms: Windows & Android](https://img.shields.io/badge/Platforms-Windows%20%26%20Android-0078D6)](./BUILD.md)

Wieloplatformowa aplikacja w Pythonie (**Flet**) do inteligentnego skanowania, walidacji (`decimal.Decimal`) i analizy polskich paragonów fiskalnych oraz e-paragonów (`.jpg`, `.jpeg`, `.png`, `.pdf`). Zaprojektowana w modelu **BYOK** (*Bring Your Own Key*) i gotowa do kompilacji jako **Windows (`.exe`)** oraz **Android (`.apk`)**.

---

## Główne funkcje

- **Multimodalny OCR paragonów przez AI:** obsługa zdjęć (`.jpg`, `.jpeg`, `.png` z korektą orientacji EXIF) oraz e-paragonów `.pdf`, z wymuszonym schematem JSON (*Structured Outputs*).
- **Obsługa wielu dostawców LLM (wspólny interfejs `BaseVisionProvider`):**
  - **Google Gemini** (`google-genai`),
  - **OpenAI / OpenRouter / lokalna Ollama** (REST API przez `httpx`, konfigurowalny `Base URL`),
  - **Anthropic Claude** (Messages API przez `httpx` z `tool_use`).
- **Reguły refundacji NFZ dla aptek:** automatyczne pobieranie rzeczywistej odpłatności pacjenta (`DO ZAPŁATY PLN` / kwota z płatności) zamiast ceny urzędowej przed refundacją; leki 100% refundowane (`BZ/`) zapisywane jako `0.00 PLN`.
- **Walidacja dat `DD.MM.RRRR` i arytmetyka `Decimal`:** sanity check zamian `DD/MM` względem daty zdjęcia w nazwie pliku, brak błędów zmiennoprzecinkowych `float`, poprawna obsługa rabatów i upustów bez dublowania kwot.
- **Normalizacja nazw i 12 kategorii wydatków:** usuwanie prefiksów kasowych (`C_`, `A_`, `B.`) i oznaczeń stawek VAT, klasyfikacja do 12 kategorii (`owoce_warzywa`, `nabial_jaja`, `pieczywo_sypkie`, `napoje_kawa_herbata`, `przekaski`, `chemia_dom`, `gastronomia`, `zdrowie_uslugi`, `apteka_leki`, `odziez_dom_prezenty`, `kultura_rozrywka`, `inne`).
- **Wykrywanie duplikatów i anomalii:** osobny widok dla plików nieczytelnych, rozbieżności sumy `> 0.05 PLN`, paragonów spoza wybranego zakresu dat oraz potencjalnych duplikatów.
- **Interaktywny Dashboard Flet (`flet-charts`):** kafelki KPI, wykresy natywne (wydatki miesięczne, kategorie, TOP 10 sklepów), TOP 10 znormalizowanych produktów oraz **3 dynamiczne wnioski oszczędnościowe** oparte na największych obszarach pozamedycznych.
- **Eksport do Excela (`.xlsx`), Markdown (`.md`) i CSV (`.csv`):** skoroszyt `openpyxl` zawiera 4 arkusze (`Podsumowanie`, `Paragony`, `Pozycje`, `Anomalie_i_poza_zakresem`), kwoty jako liczby (`#,##0.00 "zł"`), żywe formuły `SUM` / `SUMIF` / `COUNTIF` / `IFERROR` oraz natywne wykresy Excela.
- **Trwały cache SHA-256 i przycisk „Zatrzymaj”:** ponowne uruchomienie nie zużywa ponownie API na już przetworzonych plikach, a kolejkę można bezpiecznie przerwać w dowolnym momencie.

---

## Prywatność i BYOK

- Aplikacja **nie zawiera żadnych zaszytych kluczy API** ani pliku `.env` w repozytorium lub paczkach builda.
- Konfiguracja w `pyproject.toml` (`[tool.flet.app] path = "src"`) pakuje **wyłącznie katalog `src/`**, dzięki czemu prywatne pliki użytkownika (`paragony/`, `cache/`, `output/`, `.env`, `tests/`) nigdy nie trafiają do `.exe` ani `.apk`.
- Użytkownik wpisuje własny klucz API (Gemini, OpenAI, OpenRouter, Claude lub lokalny adres Ollamy bez klucza) w zakładce **Ustawienia**. Klucz jest maskowany (`password=True`) i zapisywany **wyłącznie lokalnie** w magazynie urządzenia (`ft.SharedPreferences`).
- Cache SHA-256, stan ostatniej sesji oraz wyeksportowane raporty trafiają do standardowego katalogu danych aplikacji (`FLET_APP_STORAGE_DATA` na Androidzie/Windows, w devie `%APPDATA%\ParagonyPipeline` lub `~/.local/share/paragony_pipeline`).
- Historia repozytorium oraz testy jednostkowe używają wyłącznie fikcyjnych, zanonimizowanych danych.

---

## Struktura projektu

```text
paragony-pipeline/
├── pyproject.toml               # Konfiguracja projektu, zależności Android/Windows oraz [tool.flet]
├── requirements.txt             # Lekkie zależności główne aplikacji GUI
├── BUILD.md                     # Instrukcja kompilacji Windows (.exe) i Android (.apk)
├── LICENSE                      # Licencja MIT
├── .env.example                 # Przykładowa konfiguracja wyłącznie dla opcjonalnego trybu CLI
├── .gitattributes               # Spójne końce linii LF
├── .github/workflows/
│   ├── ci.yml                   # Automatyczne testy pytest przy pushu / PR
│   └── build.yml                # Ręczny workflow budowania paczek Windows i Android
├── app.py                       # Skrót uruchamiający aplikację GUI Flet
├── cli.py                       # Opcjonalny wsadowy tryb CLI (z wykresami matplotlib)
├── main.py                      # Domyślnie uruchamia GUI; z flagami deleguje do cli.py
├── src/
│   ├── main.py                  # Punkt wejścia Flet (bootstrap pakietu src + ft.run)
│   ├── storage_paths.py         # Rozwiązywanie katalogów FLET_APP_STORAGE_DATA
│   ├── config.py                # Stałe, 12 kategorii i konfiguracja LLMProviderConfig
│   ├── schemas.py               # Schematy Pydantic (Structured Outputs) i modele Decimal
│   ├── normalize.py             # Normalizacja sklepów, prefiksów kasowych i kategorii
│   ├── providers.py             # GeminiProvider, OpenAICompatibleProvider, AnthropicProvider
│   ├── extractor.py             # Wielodostawcowy ReceiptExtractor z cache SHA-256 i cancel_event
│   ├── validator.py             # Walidacja Decimal, NFZ, sanity check dat i duplikaty
│   ├── exporter.py              # Eksport do CSV (UTF-8 z BOM)
│   ├── excel_exporter.py        # Eksport do .xlsx (formuły SUMIF/COUNTIF, wykresy Excela)
│   ├── report.py                # Generator raportu Markdown i 3 dynamicznych wniosków
│   ├── charts.py                # Opcjonalne wykresy PNG 300 DPI (tylko dla CLI)
│   └── ui/
│       ├── app_view.py          # Responsywne 4-zakładkowe GUI Flet (desktop + mobile)
│       ├── analytics.py         # Agregacje Decimal dla Dashboardu
│       ├── charts_flet.py       # Interaktywne wykresy natywne Fleta (flet-charts)
│       ├── client_storage.py    # Lokalny zapis BYOK (ft.SharedPreferences)
│       └── session_store.py     # Trwałość ostatniej sesji (bez sekretów)
└── tests/
    ├── test_validator_and_report.py
    └── test_providers_and_gui.py
```

---

## Pobieranie

Gotowe paczki instalacyjne znajdziesz w zakładce **[Releases](https://github.com/matisarnowski/paragony-pipeline/releases)** (najnowsza wersja: `v1.0.0`).

- **Windows (64-bit):** pobierz `Paragony-Pipeline-Windows.zip`, rozpakuj archiwum do wybranego folderu i uruchom `paragony-pipeline.exe` (nie wymaga instalacji Pythona).
- **Android (`arm64-v8a`):** pobierz `paragony-pipeline-arm64-v8a.apk` na telefon i zainstaluj plik `.apk` (przy pierwszym uruchomieniu zezwól na instalację aplikacji z tego źródła).

> Po pierwszym uruchomieniu otwórz zakładkę **Ustawienia**, wybierz dostawcę AI (Gemini, OpenAI, OpenRouter, Claude lub lokalna Ollama), wprowadź swój klucz API i kliknij **Testuj połączenie**.

---

## Szybki start

### 1. Instalacja lokalna i uruchomienie GUI

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
flet run
```

Możesz też uruchomić aplikację poleceniem:

```powershell
python app.py
```

Następnie otwórz zakładkę **Ustawienia**, wybierz dostawcę AI, wpisz swój klucz API (lub adres lokalnej Ollamy) i kliknij **Testuj połączenie**.

### 2. Testy jednostkowe

```powershell
pytest -v
```

### 3. Opcjonalny tryb CLI (wsadowy z wykresami `matplotlib`)

```powershell
pip install -e ".[cli,dev]"
Copy-Item .env.example .env
# Uzupełnij klucz w .env i wrzuć pliki do ./paragony
python cli.py --sample 3
python cli.py --workers 2
```

### 4. Budowanie paczek Windows (`.exe`) i Android (`.apk`)

Pełne wymagania oraz polecenia `flet build windows` i `flet build apk --split-per-abi` znajdziesz w pliku **[BUILD.md](./BUILD.md)**.

---

## Licencja

Projekt udostępniany na licencji [MIT](./LICENSE).
