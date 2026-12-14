"""Bellek içi adaptörler: testler ve Postgres'siz CPU demosu için.

Postgres adaptörüyle aynı davranışı taklit eder (kiracı ayrımı, tekilleştirme,
çakışma kontrolü). İşlem (transaction) yarım kalırsa değişiklikler geri alınır.
"""

from __future__ import annotations

import copy
import datetime as dt
import itertools
import threading
from dataclasses import dataclass, field
from types import TracebackType
from typing import Self

from esnaf.domain.errors import SlotUnavailable, TenantNotFound
from esnaf.domain.models import (
    Booking,
    BookingStatus,
    Conversation,
    ConversationStatus,
    Customer,
    Handoff,
    InboundMessage,
    Message,
    OutboundMessage,
    Tenant,
)
from esnaf.ports.queue import InboundJob


@dataclass
class _OutboxRow:
    message: OutboundMessage
    status: str = "pending"
    attempts: int = 0
    provider_id: str | None = None
    last_error: str | None = None


@dataclass
class MemoryState:
    tenants: dict[str, Tenant] = field(default_factory=dict)
    routes: dict[tuple[str, str], str] = field(default_factory=dict)
    customers: dict[int, Customer] = field(default_factory=dict)
    conversations: dict[int, Conversation] = field(default_factory=dict)
    messages: dict[int, list[Message]] = field(default_factory=dict)  # conversation_id -> mesajlar
    inbound_ids: set[tuple[str, str]] = field(default_factory=set)  # (tenant_id, external_id)
    bookings: dict[int, Booking] = field(default_factory=dict)
    handoffs: dict[int, Handoff] = field(default_factory=dict)
    outbox: dict[int, _OutboxRow] = field(default_factory=dict)
    queue: dict[int, dict] = field(default_factory=dict)


class MemoryStore:
    """Tüm bellek içi verinin sahibi. uow(tenant_id) ile iş birimi açılır."""

    def __init__(self) -> None:
        self.state = MemoryState()
        self.lock = threading.RLock()
        self._ids = itertools.count(1)

    def next_id(self) -> int:
        return next(self._ids)

    # --- kurulum --------------------------------------------------------------

    def add_tenant(self, tenant: Tenant, whatsapp_phone_number_id: str | None = None) -> None:
        with self.lock:
            self.state.tenants[tenant.id] = tenant
            if whatsapp_phone_number_id:
                self.state.routes[("whatsapp", whatsapp_phone_number_id)] = tenant.id

    def uow(self, tenant_id: str) -> MemoryUnitOfWork:
        return MemoryUnitOfWork(self, tenant_id)

    # --- kiracılar arası altyapı ----------------------------------------------

    def resolve(self, channel: str, address: str) -> str | None:
        return self.state.routes.get((channel, address))

    def outbox_rows(self) -> list[tuple[int, _OutboxRow]]:
        return sorted(self.state.outbox.items())


class MemoryUnitOfWork:
    def __init__(self, store: MemoryStore, tenant_id: str) -> None:
        self.store = store
        self.tenant_id = tenant_id
        self.tenants = _Tenants(self)
        self.customers = _Customers(self)
        self.conversations = _Conversations(self)
        self.bookings = _Bookings(self)
        self.handoffs = _Handoffs(self)
        self.outbox = _Outbox(self)
        self._snapshot: MemoryState | None = None

    @property
    def s(self) -> MemoryState:
        return self.store.state

    def __enter__(self) -> Self:
        self.store.lock.acquire()
        self._snapshot = copy.deepcopy(self.store.state)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        try:
            if exc_type is not None and self._snapshot is not None:
                self.store.state = self._snapshot  # rollback
        finally:
            self._snapshot = None
            self.store.lock.release()


class _Repo:
    def __init__(self, uow: MemoryUnitOfWork) -> None:
        self.uow = uow

    @property
    def s(self) -> MemoryState:
        return self.uow.s

    @property
    def tid(self) -> str:
        return self.uow.tenant_id


class _Tenants(_Repo):
    def get(self) -> Tenant:
        t = self.s.tenants.get(self.tid)
        if t is None:
            raise TenantNotFound(self.tid)
        return t


class _Customers(_Repo):
    def get_or_create(self, wa_id: str, name: str | None = None) -> Customer:
        for c in self.s.customers.values():
            if c.tenant_id == self.tid and c.wa_id == wa_id:
                return c
        c = Customer(id=self.uow.store.next_id(), tenant_id=self.tid, wa_id=wa_id, name=None)
        self.s.customers[c.id] = c  # type: ignore[index]
        return c

    def set_name(self, customer_id: int, name: str) -> None:
        c = self.s.customers.get(customer_id)
        if c and c.tenant_id == self.tid:
            c.name = name


class _Conversations(_Repo):
    def get_or_create(self, customer_id: int) -> Conversation:
        for c in self.s.conversations.values():
            if c.tenant_id == self.tid and c.customer_id == customer_id:
                return c
        c = Conversation(id=self.uow.store.next_id(), tenant_id=self.tid, customer_id=customer_id)
        self.s.conversations[c.id] = c  # type: ignore[index]
        self.s.messages[c.id] = []  # type: ignore[index]
        return c

    def has_inbound(self, external_id: str) -> bool:
        return (self.tid, external_id) in self.s.inbound_ids

    def recent_messages(self, conversation_id: int, limit: int) -> list[Message]:
        conv = self.s.conversations.get(conversation_id)
        if conv is None or conv.tenant_id != self.tid:
            return []
        return list(self.s.messages.get(conversation_id, [])[-limit:])

    def append(self, conversation_id: int, messages: list[Message]) -> None:
        now = dt.datetime.now(dt.UTC)
        for m in messages:
            if m.external_id:
                self.s.inbound_ids.add((self.tid, m.external_id))
            self.s.messages.setdefault(conversation_id, []).append(m.model_copy(update={"created_at": now}))

    def set_status(self, conversation_id: int, status: ConversationStatus) -> None:
        conv = self.s.conversations.get(conversation_id)
        if conv and conv.tenant_id == self.tid:
            conv.status = status


class _Bookings(_Repo):
    def _mine(self) -> list[Booking]:
        return [b for b in self.s.bookings.values() if b.tenant_id == self.tid]

    def list_between(self, start: dt.datetime, end: dt.datetime) -> list[Booking]:
        return [b for b in self._mine() if b.overlaps(start, end)]

    def find_same(self, customer_id: int, service_id: str, starts_at: dt.datetime) -> Booking | None:
        for b in self._mine():
            if (b.status == BookingStatus.CONFIRMED and b.customer_id == customer_id
                    and b.service_id == service_id and b.starts_at == starts_at):
                return b
        return None

    def add(self, booking: Booking) -> Booking:
        if any(b.overlaps(booking.starts_at, booking.ends_at) for b in self._mine()):
            raise SlotUnavailable(booking.starts_at.isoformat())
        b = booking.model_copy(update={"id": self.uow.store.next_id(), "tenant_id": self.tid})
        self.s.bookings[b.id] = b  # type: ignore[index]
        return b


class _Handoffs(_Repo):
    def add(self, handoff: Handoff) -> Handoff:
        h = handoff.model_copy(update={"id": self.uow.store.next_id(), "tenant_id": self.tid})
        self.s.handoffs[h.id] = h  # type: ignore[index]
        return h


class _Outbox(_Repo):
    def enqueue(self, message: OutboundMessage) -> int:
        mid = self.uow.store.next_id()
        self.s.outbox[mid] = _OutboxRow(message.model_copy(update={"id": mid, "tenant_id": self.tid}))
        return mid


class MemoryQueue:
    """InboundQueue + OutboxStore + TenantRouter'ın bellek içi karşılığı."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    def resolve(self, channel: str, address: str) -> str | None:
        return self.store.resolve(channel, address)

    def enqueue(self, tenant_id: str, message: InboundMessage) -> bool:
        with self.store.lock:
            q = self.store.state.queue
            if any(j["message"].external_id == message.external_id and j["message"].channel == message.channel
                   for j in q.values()):
                return False
            q[self.store.next_id()] = {"tenant_id": tenant_id, "message": message, "status": "queued",
                                       "attempts": 0}
            return True

    def claim(self, lease_seconds: int = 300) -> InboundJob | None:
        with self.store.lock:
            for jid, j in sorted(self.store.state.queue.items()):
                if j["status"] == "queued":
                    j["status"] = "processing"
                    j["attempts"] += 1
                    return InboundJob(id=jid, tenant_id=j["tenant_id"], message=j["message"], attempts=j["attempts"])
        return None

    def complete(self, job_id: int) -> None:
        self.store.state.queue[job_id]["status"] = "done"

    def fail(self, job_id: int, error: str, retry_in_seconds: int | None) -> None:
        self.store.state.queue[job_id]["status"] = "queued" if retry_in_seconds is not None else "failed"

    def ping(self) -> bool:
        return True

    # OutboxStore
    def claim_pending(self, limit: int = 10, lease_seconds: int = 60) -> list[OutboundMessage]:
        with self.store.lock:
            rows = [r for _, r in self.store.outbox_rows() if r.status == "pending"][:limit]
            for r in rows:
                r.status = "sending"
                r.attempts += 1
            return [r.message for r in rows]

    def mark_sent(self, message_id: int, provider_id: str | None) -> None:
        r = self.store.state.outbox[message_id]
        r.status, r.provider_id = "sent", provider_id

    def peek_outbox(self, tenant_id: str, after_id: int = 0) -> list[OutboundMessage]:
        """Demo/CLI için: bu kiracının after_id'den sonraki giden mesajları (durumdan bağımsız)."""
        return [r.message for i, r in self.store.outbox_rows() if i > after_id and r.message.tenant_id == tenant_id]

    def mark_failed(self, message_id: int, error: str, retry_in_seconds: int | None) -> None:
        r = self.store.state.outbox[message_id]
        r.status = "pending" if retry_in_seconds is not None else "failed"
        r.last_error = error
