"""Türk lirası (TRY) yardımcıları. Para her zaman Decimal ile tutulur, float asla."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

KURUS = Decimal("0.01")


def to_try(value: Decimal | int | str) -> Decimal:
    """Değeri kuruş hassasiyetine yuvarlar."""
    return Decimal(str(value)).quantize(KURUS, rounding=ROUND_HALF_UP)


def format_try(value: Decimal | int | str) -> str:
    """1250 -> '1.250,00 TL' (Türkçe binlik ayırıcı nokta, ondalık virgül)."""
    v = to_try(value)
    sign = "-" if v < 0 else ""
    whole, frac = f"{abs(v):.2f}".split(".")
    groups: list[str] = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"{sign}{'.'.join(groups)},{frac} TL"


def price_json(value: Decimal | int | str) -> str:
    """Araç sonucunda kullanılan biçim: '1250.00' (doğrulayıcı bunu tutar olarak okur)."""
    return f"{to_try(value):.2f}"
