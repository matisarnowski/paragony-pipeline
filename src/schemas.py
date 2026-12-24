"""Schematy danych do ekstrakcji przez Gemini (Structured Outputs) oraz zwalidowanych modeli Decimal."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

CategoryLiteral = Literal[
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
]


class ExtractedItem(BaseModel):
    """Pojedyncza pozycja wyekstrahowana przez model multimodalny."""

    nazwa_produktu: str = Field(description="Czytelna nazwa produktu z paragonu.")
    kategoria: CategoryLiteral = Field(
        description="Jedna z 7 dozwolonych kategorii produktu."
    )
    ilosc: float = Field(description="Ilość lub waga produktu (np. 1.0, 0.452).")
    cena_jednostkowa: float = Field(description="Cena jednostkowa brutto przed rabatem.")
    rabat: float = Field(
        default=0.0,
        description="Dodatnia wartość rabatu/opustu przypisanego do tej pozycji (0.0 jeśli brak).",
    )
    wartosc_koncowa: float = Field(
        description="Wartość końcowa pozycji w PLN PO odjęciu rabatu."
    )


class ExtractedReceipt(BaseModel):
    """Struktura całego paragonu zwracana jako JSON przez API."""

    data: Optional[str] = Field(
        default=None,
        description="Data zakupu w formacie YYYY-MM-DD lub null jeśli nieczytelna.",
    )
    sklep: str = Field(
        description="Znormalizowana nazwa sklepu, np. Lidl, Biedronka, Żabka, Netto."
    )
    pozycje: list[ExtractedItem] = Field(
        default_factory=list,
        description="Lista pozycji zakupowych (bez osobnych linii rabatowych i płatności).",
    )
    rabaty_ogolne: float = Field(
        default=0.0,
        description="Dodatkowe kupony/rabaty na cały paragon nieprzypisane do pojedynczej pozycji.",
    )
    suma_pln: Optional[float] = Field(
        default=None,
        description="Łączna kwota SUMA PLN odczytana z dołu paragonu lub null jeśli nieczytelna.",
    )
    czytelny: bool = Field(
        description="true jeśli paragon jest czytelny i kompletny, false w przeciwnym razie."
    )
    uwagi: str = Field(
        default="",
        description="Ewentualne uwagi o ucięciu, rozmazaniu, niejasnych rabatach lub braku danych.",
    )


@dataclass(frozen=True)
class ValidatedItem:
    """Zwalidowana pozycja paragonu oparta wyłącznie na Decimal."""

    nr_pozycji: int
    nazwa_produktu: str
    kategoria: str
    ilosc: Decimal
    cena_jednostkowa: Decimal
    rabat: Decimal
    wartosc_koncowa: Decimal


@dataclass
class ValidatedReceipt:
    """Zwalidowany paragon po przeliczeniach Decimal i kontroli spójności."""

    nazwa_pliku: str
    hash_pliku: str
    data: Optional[str]
    sklep: str
    pozycje: list[ValidatedItem]
    rabaty_ogolne: Decimal
    rabaty_lacznie: Decimal
    suma_pozycji_pln: Decimal
    suma_pln: Optional[Decimal]
    roznica_pln: Optional[Decimal]
    czytelny: bool
    do_sprawdzenia: bool
    status_walidacji: str
    powod_sprawdzenia: list[str] = field(default_factory=list)
    uwagi: str = ""
    z_cache: bool = False
