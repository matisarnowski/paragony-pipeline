"""Ekstrakcja danych z paragonów (PNG, JPG, JPEG, PDF) przez wielodostawcowy interfejs LLM z cache SHA-256."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .config import LLMProviderConfig, PROMPT_VERSION, Settings
from .providers import BaseVisionProvider, create_vision_provider, prepare_media_payload
from .schemas import ExtractedReceipt
from .storage_paths import AppStoragePaths

EXTRACTION_PROMPT = """Jesteś precyzyjnym systemem OCR i księgowania polskich paragonów fiskalnych oraz e-paragonów (m.in. Biedronka, Lidl, Żabka, Netto, Dino, Kaufland, Rossmann).

Przeanalizuj załączony paragon i zwróć ustrukturyzowany JSON zgodny ze schematem.

Zasady ekstrakcji:
1. `data`: Data zakupu w formacie `YYYY-MM-DD`. Jeśli nie da się jej jednoznacznie odczytać, ustaw `null`.
   - KRYTYCZNE: Polskie paragony zapisują daty w formacie `DD.MM.RRRR` (dzień.miesiąc.rok) lub `DD-MM-RRRR`, `RRRR-MM-DD`, albo skrót kasowy `RRrMM.DD` (np. `dn.26r12.04` oznacza `2026-12-04`, czyli 4 grudnia 2026!). NIGDY nie interpretuj dat w amerykańskim formacie `MM.DD.RRRR`!
   - UWAGA O ROKU: Odczytuj rok dokładnie tak, jak jest wydrukowany na paragonie (dla paragonów z końcówki 2026 r. NIE zamieniaj roku 2026 na 2024 ani 2025).
2. `sklep`: Znormalizowana nazwa sieci handlowej (np. "Biedronka", "Lidl", "Żabka", "Netto", "Dino", "Kaufland", "Auchan", "Carrefour", "Rossmann", "Apteka Gemini", "Medapteka").
3. `pozycje`: Lista faktycznie kupionych produktów. Dla każdej pozycji podaj:
   - `nazwa_produktu`: Czytelna nazwa produktu (bez końcowych liter stawki VAT A/B/C i bez prefiksów kasowych typu `A_`, `B_`, `C_`).
   - `kategoria`: WYŁĄCZNIE jedna z 12 wartości:
     * `owoce_warzywa` (świeże owoce, warzywa, zioła, ziemniaki, sałaty)
     * `nabial_jaja` (mleko, sery, twaróg, jogurt, kefir, masło, śmietana, jaja)
     * `pieczywo_sypkie` (chleb, bułki, bagietki, mąka, kasza, ryż, makaron, płatki, cukier, przyprawy)
     * `napoje_kawa_herbata` (woda, soki, napoje gazowane, izotoniki, kawa, herbata, mleko roślinne do picia)
     * `przekaski` (słodycze, czekolada, ciastka, chipsy, orzeszki, batony, lody, drożdżówki, słone przekąski, hot-dog/panini z Żabki)
     * `chemia_dom` (środki czystości, płyny, proszki, papier toaletowy, ręczniki papierowe, worki na śmieci, kosmetyki, higiena)
     * `gastronomia` (pizzerie, restauracje, bary, kawiarnie, obiady na wagę, dania dnia, kawa z kawiarni, opakowania/sosy gastronomiczne)
     * `zdrowie_uslugi` (stomatolog, podologia, gabinety medyczne, zabiegi, usługi zdrowotne)
     * `apteka_leki` (leki na receptę i bez recepty, syropy, krople, suplementy i produkty z apteki)
     * `odziez_dom_prezenty` (odzież, obuwie, czapki, kwiaciarnia/bukiety, rośliny doniczkowe, figurki, dekoracje, znicze, artykuły prezentowe)
     * `kultura_rozrywka` (książki, Empik, bilety do muzeum/kina/teatru, prasa, rozrywka)
     * `inne` (mięso, wędliny, ryby, tofu, hummus, dania gotowe ze sklepu spożywczego, mrożonki, konserwy, alkohol, kaucja, pozostałe)
   - `ilosc`: Ilość sztuk lub waga w kg (np. `1.0`, `2.0`, `0.452`).
   - `cena_jednostkowa`: Cena jednostkowa przed rabatem sklepowym (dla aptek: odpłatność pacjenta za 1 sztukę po refundacji NFZ!).
   - `rabat`: Dodatnia kwota rabatu/opustu sklepowego przypisanego do tej pozycji (`0.0` jeśli brak; refundacja NFZ w aptece NIE jest rabatem sklepowym).
   - `wartosc_koncowa`: Kwota końcowa zapłacona za tę pozycję PO odjęciu rabatu (`ilosc * cena_jednostkowa - rabat`).
4. KRYTYCZNE ZASADY DOTYCZĄCE APTEK I REFUNDACJI NFZ (np. Apteka Gemini, Medapteka):
   - Na paragonach aptecznych pod nazwą leku podana jest najpierw cena detaliczna/urzędowa przed refundacją (np. `1 op * 120,00 = 120,00 B`), a w kolejnej linii widnieje poziom refundacji (`BZ/`, `Rycz./`, `30%/`, `50%/`, `100%/`, `Bez recepty`) oraz **faktyczna odpłatność pacjenta** po prawej stronie (np. `0,00`, `12,50`, `3,20`, `25,00`).
   - Dla KAŻDEJ pozycji z apteki w `wartosc_koncowa` wpisz WYŁĄCZNIE **odpłatność pacjenta**, a NIGDY ceny urzędowej przed refundacją NFZ! Jeśli lek ma 100% refundacji (`BZ/` lub kwotę `0,00`), jego `wartosc_koncowa` i `cena_jednostkowa` MUSZĄ wynosić `0.00`, a `rabat = 0.0`.
   - Dla `suma_pln` na paragonie z apteki wpisz WYŁĄCZNIE kwotę faktycznie zapłaconą przez pacjenta z linii **`DO ZAPŁATY PLN`** lub z rozliczenia płatności (**`ZAPŁACONO KARTA PLN` / `GOTÓWKA`**), a NIGDY linii `SUMA PLN` pokazującej wartość brutto przed refundacją NFZ!
5. KRYTYCZNE ZASADY DOTYCZĄCE RABATÓW (szczególnie Biedronka i Lidl):
   - Linie typu `OPUST`, `RABAT`, `Rabat Lidl Plus`, `Promocja`, `Twój rabat` bezpośrednio pod produktem NIE mogą trafiać jako osobne pozycje na listę `pozycje`! Przypisz dodatnią kwotę tego upustu do pola `rabat` właściwego produktu i upewnij się, że `wartosc_koncowa` jest kwotą PO rabacie.
   - Jeśli na paragonie jest kupon/rabat ogólny na cały koszyk (np. voucher -10 zł nieprzypisany do jednego produktu), wpisz jego dodatnią kwotę w `rabaty_ogolne`.
   - ZIGNORUJ linie informacyjne i podsumowania na dole paragonu: `SUMA RABATÓW`, `ŁĄCZNY RABAT`, `OSZCZĘDZASZ`, `PTU A/B/C`, `SPRZEDAŻ OPODATKOWANA`, `KARTA`, `BLIK`, `GOTÓWKA`, `RESZTA`.
6. `suma_pln`: Kwota faktycznie do zapłaty odczytana z dołu paragonu (`DO ZAPŁATY PLN` dla aptek z refundacją, w pozostałych sklepach `SUMA PLN` / `RAZEM` / `DO ZAPŁATY`). Jeśli nieczytelna lub ucięta, ustaw `null`.
7. `czytelny`: `true`, jeśli paragon pozwala odczytać datę, sklep, pozycje i kwotę końcową; `false`, jeśli zdjęcie jest rozmazane, ucięte, zasłonięte lub brakuje kluczowych danych.
8. `uwagi`: Krótki opis ewentualnych problemów z jakością, ucięciem lub niejasnych rabatów (pusty string, jeśli wszystko jest wyraźne).
"""


class MissingApiKeyError(RuntimeError):
    """Wyjątek rzucany, gdy wymagane jest wywołanie API bez skonfigurowanego klucza."""


class DailyQuotaExhaustedError(RuntimeError):
    """Wyjątek rzucany przy wyczerpaniu dziennego limitu zapytań (RPD) dla modelu."""


class CancelledExtractionError(RuntimeError):
    """Wyjątek rzucany, gdy użytkownik przerwał przetwarzanie przyciskiem Zatrzymaj."""


@dataclass(frozen=True)
class ExtractionResult:
    """Wynik ekstrakcji wraz z metadanymi źródła (cache lub API)."""

    file_hash: str
    receipt: ExtractedReceipt
    from_cache: bool


def compute_file_sha256(path: Path) -> str:
    """Oblicza hash SHA-256 pliku w blokach po 64 KB."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def load_file_parts(path: Path) -> list[object]:
    """Zachowana funkcja pomocnicza zwracająca `types.Part` dla pliku (kompatybilność CLI)."""
    from google.genai import types

    media = prepare_media_payload(path)
    return [types.Part.from_bytes(data=media.data, mime_type=media.mime_type)]


def _is_daily_quota_error(exc: Exception) -> bool:
    msg = str(exc)
    return (
        "GenerateRequestsPerDay" in msg
        or "PerDay" in msg
        or "requests per day limit exceeded" in msg.lower()
    )


def _is_retryable_error(exc: Exception) -> bool:
    if _is_daily_quota_error(exc):
        return False
    msg = str(exc).upper()
    retry_tokens = (
        "429",
        "500",
        "502",
        "503",
        "504",
        "RESOURCE_EXHAUSTED",
        "UNAVAILABLE",
        "TIMEOUT",
        "DEADLINE",
        "READTIMEOUT",
        "CONNECTTIMEOUT",
    )
    return any(tok in msg for tok in retry_tokens)


def _extract_retry_delay_seconds(exc: Exception, attempt: int) -> float:
    match = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", str(exc))
    if match:
        delay = float(match.group(1))
        if 0 < delay <= 65.0:
            return delay + 1.0
    return 4.0 * attempt


def _sleep_interruptible(seconds: float, cancel_event: Optional[threading.Event]) -> None:
    if seconds <= 0:
        return
    if cancel_event is not None:
        if cancel_event.wait(timeout=seconds):
            raise CancelledExtractionError("Przetwarzanie zatrzymane przez użytkownika.")
        return
    time.sleep(seconds)


class ReceiptExtractor:
    """Orkiestruje ekstrakcję paragonów przez dowolnego dostawcę LLM z cache SHA-256."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        client_factory: Optional[Callable[[], object]] = None,
        *,
        cache_dir: Optional[Path] = None,
        provider_config: Optional[LLMProviderConfig] = None,
        provider: Optional[BaseVisionProvider] = None,
    ) -> None:
        self.settings = settings
        if provider_config is not None:
            self.provider_config = provider_config
        elif settings is not None:
            self.provider_config = settings.to_provider_config()
        else:
            self.provider_config = LLMProviderConfig()

        if cache_dir is not None:
            self.cache_dir = Path(cache_dir)
        elif settings is not None:
            self.cache_dir = settings.cache_dir
        else:
            self.cache_dir = AppStoragePaths.default().cache_dir

        self._client_factory = client_factory
        self._provider: Optional[BaseVisionProvider] = provider
        self._provider_lock = threading.Lock()

    def cache_path_for_hash(self, file_hash: str) -> Path:
        return self.cache_dir / f"{file_hash}.json"

    def has_cache(self, file_hash: str) -> bool:
        return self.cache_path_for_hash(file_hash).is_file()

    def count_cached_files(self) -> int:
        if not self.cache_dir.exists():
            return 0
        return sum(1 for p in self.cache_dir.glob("*.json") if p.is_file())

    def _read_cache(self, cache_path: Path) -> ExtractedReceipt:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
        extraction_data = payload["extraction"] if "extraction" in payload else payload
        return ExtractedReceipt.model_validate(extraction_data)

    def _write_cache(self, cache_path: Path, file_hash: str, source_filename: str, receipt: ExtractedReceipt) -> None:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "file_hash": file_hash,
            "source_filename": source_filename,
            "provider": self.provider_config.normalized_provider(),
            "model": self.provider_config.effective_model(),
            "prompt_version": PROMPT_VERSION,
            "cached_at": datetime.now(timezone.utc).isoformat(),
            "extraction": receipt.model_dump(mode="json"),
        }
        tmp_path = cache_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, cache_path)

    def _get_provider(self) -> BaseVisionProvider:
        if self._provider is not None:
            return self._provider
        with self._provider_lock:
            if self._provider is not None:
                return self._provider
            if self._client_factory is None and not self.provider_config.has_valid_credentials():
                raise MissingApiKeyError(
                    "Brak skonfigurowanego klucza API lub modelu. Uzupełnij konfigurację w zakładce Ustawienia."
                )
            self._provider = create_vision_provider(
                self.provider_config,
                client_factory=self._client_factory,
            )
            return self._provider

    def warmup_client(self) -> BaseVisionProvider:
        """Jednorazowo inicjalizuje dostawcę API przed pracą wielowątkową."""
        return self._get_provider()

    def test_connection(self) -> str:
        """Testuje połączenie z wybranym dostawcą LLM."""
        provider = self._get_provider()
        return provider.test_connection()

    def _call_provider_with_retry(
        self,
        path: Path,
        cancel_event: Optional[threading.Event] = None,
    ) -> ExtractedReceipt:
        provider = self._get_provider()
        last_exc: Optional[Exception] = None
        max_attempts = 5

        for attempt in range(1, max_attempts + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledExtractionError("Przetwarzanie zatrzymane przez użytkownika.")
            try:
                return provider.extract_receipt(path, EXTRACTION_PROMPT)
            except CancelledExtractionError:
                raise
            except Exception as exc:
                last_exc = exc
                if _is_daily_quota_error(exc):
                    raise DailyQuotaExhaustedError(str(exc)) from exc
                if attempt < max_attempts and _is_retryable_error(exc):
                    backoff = _extract_retry_delay_seconds(exc, attempt)
                    _sleep_interruptible(backoff, cancel_event)
                    continue
                raise

        assert last_exc is not None
        raise last_exc

    def extract(
        self,
        path: Path,
        force: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> ExtractionResult:
        """Zwraca sparsowany paragon z cache SHA-256 lub przez skonfigurowanego dostawcę LLM."""
        if cancel_event is not None and cancel_event.is_set():
            raise CancelledExtractionError("Przetwarzanie zatrzymane przez użytkownika.")

        file_hash = compute_file_sha256(path)
        cache_path = self.cache_path_for_hash(file_hash)

        if not force and cache_path.is_file():
            receipt = self._read_cache(cache_path)
            return ExtractionResult(file_hash=file_hash, receipt=receipt, from_cache=True)

        receipt = self._call_provider_with_retry(path, cancel_event=cancel_event)
        self._write_cache(cache_path, file_hash, path.name, receipt)
        if self.provider_config.api_delay_seconds > 0:
            _sleep_interruptible(self.provider_config.api_delay_seconds, cancel_event)
        return ExtractionResult(file_hash=file_hash, receipt=receipt, from_cache=False)
