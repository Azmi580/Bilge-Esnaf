"""Kiracı depolarının Postgres uygulaması (SQLAlchemy Core + psycopg 3).

Sorgular tenant_id'yi ayrıca da filtreler (indeks kullanımı); asıl yalıtım RLS'tedir.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from esnaf.domain.errors import SlotUnavailable, TenantNotFound
from esnaf.domain.models import (
    Booking,
    BookingStatus,
    Conversation,
    ConversationStatus,
    Customer,
    Handoff,
    Message,
    OutboundMessage,
    Tenant,
)
from esnaf.domain.shop import Service, ShopCard


class _PgRepo:
    def __init__(self, conn: Connection, tenant_id: str) -> None:
        self.conn = conn
        self.tid = tenant_id


class PgTenants(_PgRepo):
    def get(self) -> Tenant:
        row = self.conn.execute(text("SELECT * FROM tenants WHERE id = :t"), {"t": self.tid}).mappings().first()
        if row is None:
            raise TenantNotFound(self.tid)
        services = self.conn.execute(
            text("SELECT id, name, duration_min, price_try FROM services "
                 "WHERE tenant_id = :t AND active ORDER BY sort_order, id"), {"t": self.tid}
        ).mappings().all()
        profile = dict(row["profile"])
        card = ShopCard(tenant_id=str(row["id"]), name=row["name"], kind=row["kind"],
                        services=[Service(**dict(s)) for s in services], **profile)
        return Tenant(id=str(row["id"]), slug=row["slug"], card=card, timezone=row["timezone"],
                      owner_wa_id=row["owner_wa_id"], iban=row["iban"], iban_holder=row["iban_holder"],
                      iban_verified=row["iban_verified"])


class PgCustomers(_PgRepo):
    def get_or_create(self, wa_id: str, name: str | None = None) -> Customer:
        row = self.conn.execute(text(
            "INSERT INTO customers (tenant_id, wa_id) VALUES (:t, :w) "
            "ON CONFLICT (tenant_id, wa_id) DO UPDATE SET last_seen_at = now() "
            "RETURNING id, wa_id, name"), {"t": self.tid, "w": wa_id}).mappings().one()
        return Customer(id=row["id"], tenant_id=self.tid, wa_id=row["wa_id"], name=row["name"])

    def set_name(self, customer_id: int, name: str) -> None:
        self.conn.execute(text("UPDATE customers SET name = :n WHERE id = :c AND tenant_id = :t"),
                          {"n": name, "c": customer_id, "t": self.tid})


class PgConversations(_PgRepo):
    def get_or_create(self, customer_id: int) -> Conversation:
        row = self.conn.execute(text(
            "INSERT INTO conversations (tenant_id, customer_id) VALUES (:t, :c) "
            "ON CONFLICT (tenant_id, customer_id) DO UPDATE SET updated_at = now() "
            "RETURNING id, customer_id, status"), {"t": self.tid, "c": customer_id}).mappings().one()
        return Conversation(id=row["id"], tenant_id=self.tid, customer_id=row["customer_id"],
                            status=ConversationStatus(row["status"]))

    def has_inbound(self, external_id: str) -> bool:
        return self.conn.execute(
            text("SELECT 1 FROM messages WHERE tenant_id = :t AND external_id = :e"),
            {"t": self.tid, "e": external_id}).first() is not None

    def recent_messages(self, conversation_id: int, limit: int) -> list[Message]:
        rows = self.conn.execute(text(
            "SELECT role, content, external_id, created_at FROM messages "
            "WHERE tenant_id = :t AND conversation_id = :c ORDER BY id DESC LIMIT :n"),
            {"t": self.tid, "c": conversation_id, "n": limit}).mappings().all()
        return [Message(**dict(r)) for r in reversed(rows)]

    def append(self, conversation_id: int, messages: list[Message]) -> None:
        if not messages:
            return
        self.conn.execute(
            text("INSERT INTO messages (tenant_id, conversation_id, role, content, external_id) "
                 "VALUES (:t, :c, :r, :content, :e)"),
            [{"t": self.tid, "c": conversation_id, "r": m.role, "content": m.content, "e": m.external_id}
             for m in messages],
        )

    def set_status(self, conversation_id: int, status: ConversationStatus) -> None:
        self.conn.execute(text("UPDATE conversations SET status = :s, updated_at = now() "
                               "WHERE id = :c AND tenant_id = :t"),
                          {"s": status.value, "c": conversation_id, "t": self.tid})


_BOOKING_COLS = "id, tenant_id, customer_id, service_id, customer_name, starts_at, ends_at, price_try, status"


def _booking(row) -> Booking:
    d = dict(row)
    d["tenant_id"] = str(d["tenant_id"])
    d["status"] = BookingStatus(d["status"])
    return Booking(**d)


class PgBookings(_PgRepo):
    def list_between(self, start: dt.datetime, end: dt.datetime) -> list[Booking]:
        rows = self.conn.execute(text(
            f"SELECT {_BOOKING_COLS} FROM bookings WHERE tenant_id = :t AND status = 'confirmed' "
            "AND starts_at < :e AND ends_at > :s ORDER BY starts_at"),
            {"t": self.tid, "s": start, "e": end}).mappings().all()
        return [_booking(r) for r in rows]

    def find_same(self, customer_id: int, service_id: str, starts_at: dt.datetime) -> Booking | None:
        row = self.conn.execute(text(
            f"SELECT {_BOOKING_COLS} FROM bookings WHERE tenant_id = :t AND status = 'confirmed' "
            "AND customer_id = :c AND service_id = :sv AND starts_at = :s"),
            {"t": self.tid, "c": customer_id, "sv": service_id, "s": starts_at}).mappings().first()
        return _booking(row) if row else None

    def add(self, booking: Booking) -> Booking:
        params = {"t": self.tid, "c": booking.customer_id, "sv": booking.service_id, "n": booking.customer_name,
                  "s": booking.starts_at, "e": booking.ends_at, "p": booking.price_try}
        try:
            # SAVEPOINT: çakışma hatası dış işlemi bozmasın.
            with self.conn.begin_nested():
                row = self.conn.execute(text(
                    "INSERT INTO bookings (tenant_id, customer_id, service_id, customer_name, starts_at, ends_at, "
                    f"price_try) VALUES (:t, :c, :sv, :n, :s, :e, :p) RETURNING {_BOOKING_COLS}"), params
                ).mappings().one()
        except IntegrityError as e:
            if getattr(e.orig, "sqlstate", None) == "23P01":  # exclusion_violation
                raise SlotUnavailable(booking.starts_at.isoformat()) from e
            raise
        return _booking(row)


class PgHandoffs(_PgRepo):
    def add(self, handoff: Handoff) -> Handoff:
        hid = self.conn.execute(text(
            "INSERT INTO handoffs (tenant_id, conversation_id, reason, urgency) VALUES (:t, :c, :r, :u) "
            "RETURNING id"), {"t": self.tid, "c": handoff.conversation_id, "r": handoff.reason,
                              "u": handoff.urgency}).scalar_one()
        return handoff.model_copy(update={"id": hid, "tenant_id": self.tid})


class PgOutboxWriter(_PgRepo):
    def enqueue(self, message: OutboundMessage) -> int:
        return int(self.conn.execute(text(
            "INSERT INTO outbox (tenant_id, channel, channel_address, recipient, kind, body) "
            "VALUES (:t, :ch, :addr, :to, :k, :b) RETURNING id"),
            {"t": self.tid, "ch": message.channel, "addr": message.channel_address, "to": message.recipient,
             "k": message.kind, "b": message.body}).scalar_one())


