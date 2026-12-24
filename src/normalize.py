"""Funkcje normalizacji nazw sklepów, kategorii i nazw produktów."""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

from .config import ALLOWED_CATEGORIES

_STORE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(biedronk\w*|jeronimo\s+martins|\bjmp\b)", re.IGNORECASE), "Biedronka"),
    (re.compile(r"\blidl\b", re.IGNORECASE), "Lidl"),
    (re.compile(r"\b[zż]abk[aą]\b", re.IGNORECASE), "Żabka"),
    (re.compile(r"\bnetto\b", re.IGNORECASE), "Netto"),
    (re.compile(r"\bdino\b", re.IGNORECASE), "Dino"),
    (re.compile(r"\bkaufland\b", re.IGNORECASE), "Kaufland"),
    (re.compile(r"\bauchan\b", re.IGNORECASE), "Auchan"),
    (re.compile(r"\bcarrefour\b", re.IGNORECASE), "Carrefour"),
    (re.compile(r"\brossmann\b", re.IGNORECASE), "Rossmann"),
    (re.compile(r"\bstokrotk\w*\b", re.IGNORECASE), "Stokrotka"),
    (re.compile(r"\blewiatan\b", re.IGNORECASE), "Lewiatan"),
    (re.compile(r"\baldi\b", re.IGNORECASE), "Aldi"),
    (re.compile(r"\bpepco\b", re.IGNORECASE), "Pepco"),
    (re.compile(r"\baction\b", re.IGNORECASE), "Action"),
    (re.compile(r"\bhebe\b", re.IGNORECASE), "Hebe"),
    (re.compile(r"\borlen\b", re.IGNORECASE), "Orlen"),
    (re.compile(r"\bintermarch[eé]\b", re.IGNORECASE), "Intermarché"),
    (re.compile(r"\bpolo\s*market\b", re.IGNORECASE), "POLOmarket"),
    (re.compile(r"\bdealz\b", re.IGNORECASE), "Dealz"),
    (re.compile(r"\bempik\b", re.IGNORECASE), "Empik"),
    (re.compile(r"\bshell\b", re.IGNORECASE), "Shell"),
    (re.compile(r"\bbp\b", re.IGNORECASE), "BP"),
    (re.compile(r"\bamic\b", re.IGNORECASE), "Amic"),
    (re.compile(r"\be\.?\s*leclerc\b", re.IGNORECASE), "E.Leclerc"),
    (re.compile(r"\bapteka\s+gemini\b", re.IGNORECASE), "Apteka Gemini"),
    (re.compile(r"\bmedapteka\b", re.IGNORECASE), "Medapteka"),
]

_VAT_SUFFIX_RE = re.compile(r"(?:\s+(?:PTU\s*)?[A-D]|\s+PTU)$", re.IGNORECASE)
_POS_PREFIX_UNDERSCORE_RE = re.compile(r"^[A-Z]_\s*")
_POS_PREFIX_DOT_RE = re.compile(r"^[A-D]\.(?=[A-ZŻŹĆĄŚĘŁÓŃ])")
_SPACE_RE = re.compile(r"\s+")

_PHARMACY_STORE_RE = re.compile(r"\b(apteka|medapteka)\b", re.IGNORECASE)
_HEALTH_STORE_RE = re.compile(r"\b(stomatolog\w*|przychodni\w*|klinik\w*|medycz\w*)\b", re.IGNORECASE)
_HEALTH_ITEM_RE = re.compile(r"\b(podologi\w*|usun\.?\s*kamien\w*|stomatolog\w*|wizyta)\b", re.IGNORECASE)
_GASTRO_STORE_RE = re.compile(
    r"\b(pizzeri\w*|restauracj\w*|kawiarni\w*|bistro|bar|kebab|sushi|mcdonald|kfc)\b",
    re.IGNORECASE,
)
_CULTURE_STORE_RE = re.compile(r"\b(empik|muzeum|kino|teatr|ksi[eę]garni\w*|filharmoni\w*)\b", re.IGNORECASE)
_CULTURE_ITEM_RE = re.compile(r"\b(bilet|opowie[sś]ci|ksi[aą][zż]k\w*)\b", re.IGNORECASE)
_RETAIL_HOME_STORE_RE = re.compile(
    r"\b(butik|kwiaciarni\w*|pepco|action|ikea|reserved|sinsay|ccc|deichmann)\b",
    re.IGNORECASE,
)
_RETAIL_HOME_ITEM_RE = re.compile(
    r"\b(spodnie|jeans|czapka|koszula|bluza|buty|figurka|bukiet\w*|storcz\w*|phalenopsis|"
    r"sansevieria|znicz\w*|prezent\w*)\b",
    re.IGNORECASE,
)


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).replace("ł", "l").replace("Ł", "L")


def normalize_store(raw_name: Optional[str]) -> str:
    """Normalizuje nazwę sklepu do ujednoliconej formy sieciowej."""
    if not raw_name:
        return "Nieznany"
    cleaned = _SPACE_RE.sub(" ", raw_name).strip()
    if not cleaned:
        return "Nieznany"

    ascii_variant = _strip_accents(cleaned)
    for pattern, canonical in _STORE_PATTERNS:
        if pattern.search(cleaned) or pattern.search(ascii_variant):
            return canonical

    return cleaned


def normalize_category(raw_category: Optional[str]) -> str:
    """Waliduje kategorię produktu względem listy dozwolonych kategorii."""
    if not raw_category:
        return "inne"
    candidate = raw_category.strip().lower()
    if candidate in ALLOWED_CATEGORIES:
        return candidate
    return "inne"


def clean_product_name(name: str) -> str:
    """Czyści nazwę produktu z prefiksów kasowych (np. C_, A_, B.) oraz końcowych stawek VAT."""
    cleaned = _SPACE_RE.sub(" ", (name or "").strip())
    if not cleaned:
        return "Nieznany produkt"

    cleaned = _POS_PREFIX_UNDERSCORE_RE.sub("", cleaned)
    cleaned = _POS_PREFIX_DOT_RE.sub("", cleaned)
    cleaned = _VAT_SUFFIX_RE.sub("", cleaned).strip()
    cleaned = _SPACE_RE.sub(" ", cleaned).strip()
    return cleaned or "Nieznany produkt"


def normalize_product_name(name: str) -> tuple[str, str]:
    """Zwraca parę (klucz_grupowania, czytelna_nazwa_wyswietlana) dla pozycji."""
    display = clean_product_name(name)
    key = _SPACE_RE.sub(" ", display.casefold()).strip()
    return (key, display)


def refine_category(store: str, product_name: str, raw_category: Optional[str]) -> str:
    """Doprecyzowuje kategorię na podstawie sklepu i nazwy produktu, rozbijając dawne `inne`."""
    base = normalize_category(raw_category)
    store_clean = store or ""
    prod_clean = clean_product_name(product_name)
    prod_lower = prod_clean.casefold()

    if _PHARMACY_STORE_RE.search(store_clean):
        return "apteka_leki"

    if _HEALTH_STORE_RE.search(store_clean) or _HEALTH_ITEM_RE.search(prod_clean):
        return "zdrowie_uslugi"

    if _GASTRO_STORE_RE.search(store_clean):
        return "gastronomia"

    if _CULTURE_STORE_RE.search(store_clean) or _CULTURE_ITEM_RE.search(prod_clean):
        return "kultura_rozrywka"

    if _RETAIL_HOME_STORE_RE.search(store_clean) or _RETAIL_HOME_ITEM_RE.search(prod_clean):
        return "odziez_dom_prezenty"

    if base == "inne":
        if "budwe 0%" in prod_lower or "piwo 0%" in prod_lower:
            return "napoje_kawa_herbata"
        if "zapałki" in prod_lower or "zapalki" in prod_lower or prod_lower.startswith("torba "):
            return "chemia_dom"
        if prod_lower == "kosz":
            return "odziez_dom_prezenty"

    return base
