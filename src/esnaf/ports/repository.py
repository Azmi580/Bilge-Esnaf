"""Kiracıya ait depo portları ve iş birimi (unit of work).

Bir UnitOfWork tek bir kiracı için tek bir veritabanı işlemidir. Postgres
adaptörü işlem başında `SET LOCAL app.tenant_id` yapar; böylece RLS başka
kiracının satırlarını hiç göstermez.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from types import TracebackType
from typing import Protocol, Self

from esnaf.domain.models import (
    Booking,
    Conversation,
    ConversationStatus,
    Customer,
    Handoff,
    Message,
    OutboundMessage,
    Tenant,
)


class TenantRepository(Protocol):
    def get(self) -> Tenant:
        """Geçerli kiracıyı (kart ve hizmetlerle) döndürür; yoksa TenantNotFound."""
        ...


class CustomerRepository(Protocol):
    def get_or_create(self, wa_id: str, name: str | None = None) -> Customer: ...

    def set_name(self, customer_id: int, name: str) -> None: ...


class ConversationRepository(Protocol):
    def get_or_create(self, customer_id: int) -> Conversation: ...

    def has_inbound(self, external_id: str) -> bool:
        """Bu WhatsApp mesajı daha önce işlendi mi? (idempotency)"""
        ...

    def recent_messages(self, conversation_id: int, limit: int) -> list[Message]:
        """Son `limit` mesaj, eskiden yeniye."""
        ...

    def append(self, conversation_id: int, messages: list[Message]) -> None: ...

    def set_status(self, conversation_id: int, status: ConversationStatus) -> None: ...


class BookingRepository(Protocol):
    def list_between(self, start: dt.datetime, end: dt.datetime) -> list[Booking]:
        """Bu aralıkla kesişen onaylı randevular."""
        ...

    def find_same(self, customer_id: int, service_id: str, starts_at: dt.datetime) -> Booking | None:
        """Aynı müşteri, hizmet ve saat için onaylı randevu (idempotency)."""
        ...

    def add(self, booking: Booking) -> Booking:
        """Ekler; saat çakışırsa SlotUnavailable fırlatır (işlemi bozmadan)."""
        ...


class HandoffRepository(Protocol):
    def add(self, handoff: Handoff) -> Handoff: ...


class OutboxWriter(Protocol):
    def enqueue(self, message: OutboundMessage) -> int:
        """Giden mesajı aynı işlem içinde outbox'a yazar."""
        ...


class UnitOfWork(Protocol):
    """Depolar __enter__ sonrası kullanılabilir (salt okunur öznitelikler)."""

    @property
    def tenant_id(self) -> str: ...
    @property
    def tenants(self) -> TenantRepository: ...
    @property
    def customers(self) -> CustomerRepository: ...
    @property
    def conversations(self) -> ConversationRepository: ...
    @property
    def bookings(self) -> BookingRepository: ...
    @property
    def handoffs(self) -> HandoffRepository: ...
    @property
    def outbox(self) -> OutboxWriter: ...

    def __enter__(self) -> Self: ...

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        """İstisna yoksa commit, varsa rollback."""
        ...


UnitOfWorkFactory = Callable[[str], UnitOfWork]
