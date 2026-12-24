# Instrukcja uruchamiania i kompilacji (`Windows .exe` oraz `Android .apk`)

Projekt jest skonfigurowany w [pyproject.toml](./pyproject.toml) pod **Flet 1.1+** z izolacją paczki builda `[tool.flet.app] path = "src"`. Dzięki temu do finalnych paczek (`.exe` i `.apk`) trafia **wyłącznie kod z `src/`** — pliki `.env`, `paragony/`, `cache/`, `output/` oraz `tests/` nigdy nie są pakowane.

---

## 1. Uruchomienie lokalne (tryb developerski)

```powershell
cd paragony-pipeline
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\flet.exe run
```

Alternatywnie bezpośrednio przez Pythona:

```powershell
.\.venv\Scripts\python.exe app.py
```

Po uruchomieniu przejdź do zakładki **Ustawienia**, wybierz dostawcę LLM (Google Gemini, OpenAI / OpenRouter / lokalna Ollama albo Anthropic Claude), wklej swój klucz API (BYOK) i kliknij **Testuj połączenie**. Konfiguracja zapisywana jest wyłącznie lokalnie w `ft.SharedPreferences` na urządzeniu.

---

## 2. Kompilacja dla Windows (`.exe`)

### Wymagania wstępne
1. System Windows 10/11 (64-bit).
2. Zainstalowane **Visual Studio 2022** lub **Build Tools for Visual Studio** z workloadem *Desktop development with C++* oraz *Windows 10/11 SDK*.
3. Narzędzie `flet-cli` (instalowane automatycznie przez `flet[all]`). Przy pierwszym uruchomieniu Flet sam pobierze Flutter SDK.

### Polecenie budowania
```powershell
cd paragony-pipeline
.\.venv\Scripts\flet.exe build windows
```

### Wynik
Gotowa paczka znajduje się w katalogu `build\windows\`: zawiera plik wykonywalny `.exe`, wymagane biblioteki DLL oraz osadzone środowisko Python.

---

## 3. Kompilacja dla Android (`.apk`)

### Wymagania wstępne
1. Połączenie z internetem przy pierwszym buildzie — Flet automatycznie pobiera Flutter SDK, Android SDK, JDK oraz prekompilowane koła mobilne (np. `pydantic-core`, `Pillow`) z `pypi.flet.dev`.
2. Z głównych zależności w `pyproject.toml` usunięto ciężkie pakiety C/C++ (`pymupdf`, `matplotlib`), przenosząc je do opcjonalnego extra `[cli]`.

### Polecenie budowania
```powershell
cd paragony-pipeline
.\.venv\Scripts\flet.exe build apk
```

Aby zbudować osobne, mniejsze pliki APK pod każdą architekturę CPU (`arm64-v8a`, `armeabi-v7a`, `x86_64`), użyj:

```powershell
.\.venv\Scripts\flet.exe build apk --split-per-abi
```

### Wynik
Gotowe pliki `.apk` znajdziesz w katalogu `build/apk/`.

---

## 4. Ścieżki danych i bezpieczeństwo (BYOK)

- **Cache SHA-256**, **ostatnia sesja** oraz **eksporty (`.xlsx`, `.md`, `.csv`)** trafiają do standardowego katalogu danych aplikacji:
  - `FLET_APP_STORAGE_DATA` (ustawiane automatycznie przez Flet na Windows i Androidzie),
  - fallback deweloperski: `%APPDATA%\ParagonyPipeline` (Windows) lub `~/.local/share/paragony_pipeline` (POSIX).
- **Klucz API** nigdy nie jest zapisywany w pliku `.json`, `.env` ani w paczce instalacyjnej — wyłącznie w lokalnym magazynie urządzenia (`ft.SharedPreferences`).
- Dla lokalnej **Ollamy** na emulatorze Androida użyj adresu `http://10.0.2.2:11434/v1` (zamiast `localhost`).

---

## 5. Opcjonalny tryb CLI (wsadowy z wykresami `matplotlib`)

Jeśli chcesz korzystać z dawnego trybu wsadowego CLI i wykresów PNG generowanych przez `matplotlib`:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[cli,dev]"
.\.venv\Scripts\python.exe cli.py --workers 2
```
