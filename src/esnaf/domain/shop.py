"""Esnaf (dükkan) alan modelleri.

Bu modeller dış dünyadan (veritabanı, WhatsApp, LLM) bağımsızdır.
Dükkan kartı (ShopCard) LLM'e bağlam olarak verilir. Fiyatlar kartta
BULUNMAZ: fiyat her zaman get_price aracıyla veritabanından gelir.
"""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field

GUNLER = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


class Service(BaseModel):
    """Dükkanın verdiği bir hizmet (ör. saç kesimi)."""

    id: str = Field(pattern=r"^[a-z0-9_]+$")
    name: str
    duration_min: int = Field(gt=0, le=600)
    price_try: Decimal = Field(ge=0)  # LLM'e kartta gösterilmez; get_price döndürür


class DayHours(BaseModel):
    open: str = Field(pattern=r"^\d{2}:\d{2}$")
    close: str = Field(pattern=r"^\d{2}:\d{2}$")


class ShopCard(BaseModel):
    """LLM'in bağlamına giren, güncel ve doğrulanmış dükkan bilgisi."""

    tenant_id: str
    name: str
    kind: str  # berber | kuafor
    address: str
    directions: str | None = None
    parking: str | None = None
    # 0=Pazartesi ... 6=Pazar; None = kapalı
    hours: list[DayHours | None] = Field(min_length=7, max_length=7)
    services: list[Service]
    payment: str
    policy: str | None = None
    campaign: str | None = None
    extra: str | None = None
    slot_minutes: int = 30

    def service(self, service_id: str) -> Service | None:
        return next((s for s in self.services if s.id == service_id), None)

    def hours_text(self) -> str:
        def fmt(h: DayHours | None) -> str:
            return "kapalı" if h is None else f"{h.open}–{h.close}"

        parts, i = [], 0
        while i < 7:
            j = i
            while j + 1 < 7 and self.hours[j + 1] == self.hours[i]:
                j += 1
            span = GUNLER[i] if i == j else f"{GUNLER[i]}–{GUNLER[j]}"
            parts.append(f"{span} {fmt(self.hours[i])}")
            i = j + 1
        return ", ".join(parts)
