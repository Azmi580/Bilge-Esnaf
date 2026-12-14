"""Beş aracın çalışma zamanı uygulaması (tools/schemas.py sözleşmesine göre).

Araç sonuçları JSON'a çevrilip modele `tool` turu olarak verilir. Hatalar
istisna olarak değil {"error": ...} olarak döner; model buna göre cevap verir
ya da devreder. Para alanları "price_try" gibi anahtarlarla, "1250.00"
biçiminde döner: doğrulayıcı (validator) tutarları bu anahtarlardan toplar.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Literal
from zoneinfo import ZoneInfo

from esnaf.application.booking import compute_free_slots, fits_opening_hours, looks_like_confirmation
from esnaf.application.handoff import create_handoff
from esnaf.application.prompting import tarih_yazi
from esnaf.domain.errors import SlotUnavailable
from esnaf.domain.models import Booking, Conversation, Customer, OutboundMessage, Tenant
from esnaf.domain.money import format_try, price_json
from esnaf.ports.repository import UnitOfWork
from esnaf.tools.schemas import TOOLS_BY_NAME

log = logging.getLogger(__name__)

MAX_DAYS_AHEAD = 60


class ToolExecutor:
    """Bir sohbet turu için araç çalıştırıcı. Tek bir UnitOfWork içinde yaşar."""

    def __init__(
        self,
        uow: UnitOfWork,
        tenant: Tenant,
        customer: Customer,
        conversation: Conversation,
        now: dt.datetime,
        channel_address: str | None = None,
    ) -> None:
        self.uow = uow
        self.tenant = tenant
        self.card = tenant.card
        self.customer = customer
        self.conversation = conversation
        self.tz = ZoneInfo(tenant.timezone)
        self.now = now.astimezone(self.tz)
        self.channel_address = channel_address
        self.last_user_text: str | None = None
        self.handed_off = False

    def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name not in TOOLS_BY_NAME:
            return {"error": "unknown_tool", "name": name}
        handler = getattr(self, f"_tool_{name}")
        try:
            return handler(**args)
        except TypeError as e:  # parse_action zaten kontrol eder; savunma amaçlı
            return {"error": "bad_arguments", "detail": str(e)}

    # --- yardımcılar ---------------------------------------------------------

    def _service_error(self, service_id: str) -> dict[str, Any]:
        return {"error": "unknown_service", "service_id": service_id, "service_ids": [s.id for s in self.card.services]}

    def _parse_date(self, value: str) -> dt.date | dict[str, Any]:
        try:
            day = dt.date.fromisoformat(value)
        except ValueError:
            return {"error": "invalid_date", "date": value}
        today = self.now.date()
        if day < today:
            return {"error": "past_date", "date": value, "today": today.isoformat()}
        if day > today + dt.timedelta(days=MAX_DAYS_AHEAD):
            return {"error": "too_far", "date": value, "max_days_ahead": MAX_DAYS_AHEAD}
        return day

    def _free_slots(self, service_id: str, day: dt.date) -> list[str]:
        start = dt.datetime.combine(day, dt.time(0), self.tz)
        bookings = self.uow.bookings.list_between(start, start + dt.timedelta(days=1))
        return compute_free_slots(self.card, service_id, day, self.tz, bookings, self.now)

    # --- araçlar -------------------------------------------------------------

    def _tool_get_price(self, service_id: str) -> dict[str, Any]:
        svc = self.card.service(service_id)
        if svc is None:
            return self._service_error(service_id)
        return {
            "service_id": svc.id,
            "name": svc.name,
            "duration_min": svc.duration_min,
            "price_try": price_json(svc.price_try),
        }

    def _tool_check_slots(self, date: str, service_id: str) -> dict[str, Any]:
        if self.card.service(service_id) is None:
            return self._service_error(service_id)
        day = self._parse_date(date)
        if isinstance(day, dict):
            return day
        closed = self.card.hours[day.weekday()] is None
        slots = [] if closed else self._free_slots(service_id, day)
        return {"date": day.isoformat(), "day_text": tarih_yazi(day), "service_id": service_id,
                "closed": closed, "slots": slots}

    def _tool_book_slot(self, service_id: str, date: str, time: str, customer_name: str) -> dict[str, Any]:
        svc = self.card.service(service_id)
        if svc is None:
            return self._service_error(service_id)
        day = self._parse_date(date)
        if isinstance(day, dict):
            return day
        try:
            t = dt.time.fromisoformat(time)
        except ValueError:
            return {"error": "invalid_time", "time": time}
        name = customer_name.strip()
        if not name:
            return {"error": "missing_name"}
        if not looks_like_confirmation(self.last_user_text):
            # Kural: onaydan sonra book_slot. Model ihlal etse bile engellemiyoruz, sadece logluyoruz.
            log.warning("book_slot onay görünmeyen bir mesajdan sonra çağrıldı (tenant=%s)", self.tenant.id)

        start = dt.datetime.combine(day, t, self.tz)
        end = start + dt.timedelta(minutes=svc.duration_min)
        assert self.customer.id is not None
        existing = self.uow.bookings.find_same(self.customer.id, svc.id, start)
        if existing is not None:
            return self._booking_result(existing, svc.name, status="already_booked")
        if start <= self.now:
            return {"error": "past_time", "date": date, "time": time,
                    "alternatives": self._free_slots(svc.id, day)[:3]}
        if not fits_opening_hours(self.card, start, end, self.tz):
            return {"error": "outside_hours", "date": date, "time": time,
                    "alternatives": self._free_slots(svc.id, day)[:3]}
        try:
            booking = self.uow.bookings.add(
                Booking(tenant_id=self.tenant.id, customer_id=self.customer.id, service_id=svc.id,
                        customer_name=name, starts_at=start, ends_at=end, price_try=svc.price_try)
            )
        except SlotUnavailable:
            return {"error": "slot_taken", "date": date, "time": time,
                    "alternatives": self._free_slots(svc.id, day)[:3]}
        self.uow.customers.set_name(self.customer.id, name)
        if self.tenant.owner_wa_id:
            self.uow.outbox.enqueue(OutboundMessage(
                tenant_id=self.tenant.id, channel_address=self.channel_address, recipient=self.tenant.owner_wa_id,
                kind="owner_alert",
                body=f"Yeni randevu: {name}, {svc.name}, {tarih_yazi(day)} {time} ({format_try(svc.price_try)})",
            ))
        return self._booking_result(booking, svc.name, status="confirmed")

    def _booking_result(self, b: Booking, service_name: str, status: str) -> dict[str, Any]:
        local = b.starts_at.astimezone(self.tz)
        return {"status": status, "booking_id": b.id, "service_id": b.service_id, "service_name": service_name,
                "date": local.date().isoformat(), "day_text": tarih_yazi(local.date()),
                "time": local.strftime("%H:%M"), "customer_name": b.customer_name,
                "price_try": price_json(b.price_try)}

    def _tool_get_iban(self) -> dict[str, Any]:
        if not (self.tenant.iban and self.tenant.iban_verified):
            return {"error": "iban_unavailable"}
        return {"iban": self.tenant.iban, "account_holder": self.tenant.iban_holder or self.card.name}

    def _tool_handoff(self, reason: str, urgency: str = "normal") -> dict[str, Any]:
        level: Literal["normal", "high"] = "high" if urgency == "high" else "normal"
        h = create_handoff(self.uow, self.tenant, self.customer, self.conversation, reason, level,
                           channel_address=self.channel_address)
        self.handed_off = True
        return {"status": "handed_off", "handoff_id": h.id, "urgency": level}
