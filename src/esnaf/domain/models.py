"""Kiracı (tenant), müşteri, randevu, sohbet ve mesaj modelleri.

Her işletme bir kiracıdır. Bütün kayıtlar tenant_id taşır; veritabanında
satır düzeyi güvenlik (RLS) bu alana göre çalışır (ADR 0006).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field

from esnaf.domain.shop import ShopCard

Role = Literal["system", "user", "assistant", "tool"]


class Tenant(BaseModel):
    """Bir işletme. card: LLM'e giden doğrulanmış dükkan kartı."""

    id: str
    slug: str
    card: ShopCard
    timezone: str = "Europe/Istanbul"
    owner_wa_id: str | None = None  # devretme bildirimi gidecek numara
    iban: str | None = None
    iban_holder: str | None = None
    iban_verified: bool = False  # sadece doğrulanmış IBAN müşteriye verilir


class Customer(BaseModel):
    id: int | None = None
    tenant_id: str
    wa_id: str  # WhatsApp numarası (kişisel veri)
    name: str | None = None


class BookingStatus(StrEnum):
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


class Booking(BaseModel):
    id: int | None = None
    tenant_id: str
    customer_id: int
    service_id: str
    customer_name: str
    starts_at: dt.datetime  # saat dilimli
    ends_at: dt.datetime
    price_try: Decimal
    status: BookingStatus = BookingStatus.CONFIRMED

    def overlaps(self, start: dt.datetime, end: dt.datetime) -> bool:
        return self.status == BookingStatus.CONFIRMED and self.starts_at < end and start < self.ends_at


class ConversationStatus(StrEnum):
    OPEN = "open"
    HANDOFF = "handoff"  # işletme sahibine devredildi


class Conversation(BaseModel):
    id: int | None = None
    tenant_id: str
    customer_id: int
    status: ConversationStatus = ConversationStatus.OPEN


class Message(BaseModel):
    """Sohbetin bir turu. assistant içeriği eylem JSON'u, tool içeriği araç sonucu JSON'udur."""

    role: Role
    content: str
    external_id: str | None = None  # WhatsApp mesaj kimliği (sadece user)
    created_at: dt.datetime | None = None

    def as_prompt(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


class Handoff(BaseModel):
    id: int | None = None
    tenant_id: str
    conversation_id: int
    reason: str
    urgency: Literal["normal", "high"] = "normal"
    status: Literal["open", "resolved"] = "open"


class InboundKind(StrEnum):
    TEXT = "text"
    AUDIO = "audio"
    UNSUPPORTED = "unsupported"


class InboundMessage(BaseModel):
    """Kanaldan bağımsız gelen mesaj (WhatsApp webhook'undan üretilir)."""

    channel: str = "whatsapp"
    channel_address: str  # bizim numaramız (WhatsApp phone_number_id)
    external_id: str  # mesaj kimliği; tekilleştirme anahtarı
    sender: str  # müşterinin wa_id'si
    sender_name: str | None = None
    kind: InboundKind
    text: str | None = None
    media_id: str | None = None
    timestamp: dt.datetime = Field(default_factory=lambda: dt.datetime.now(dt.UTC))


class OutboundMessage(BaseModel):
    """Outbox'a yazılan giden mesaj."""

    id: int | None = None
    tenant_id: str
    channel: str = "whatsapp"
    channel_address: str | None = None  # gönderen numara (phone_number_id)
    recipient: str
    kind: Literal["text", "owner_alert"] = "text"
    body: str
