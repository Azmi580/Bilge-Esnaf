from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from esnaf.application.booking import compute_free_slots, looks_like_confirmation
from esnaf.domain.models import Booking
from esnaf.domain.money import format_try, price_json
from esnaf.seed import demo_tenant
from tests.conftest import IST, NOW


@pytest.mark.parametrize(("v", "s"), [(350, "350,00 TL"), (Decimal("1250"), "1.250,00 TL"),
                                      (Decimal("1234567.5"), "1.234.567,50 TL"), (Decimal("0.005"), "0,01 TL")])
def test_format_try(v, s):
    assert format_try(v) == s


def test_price_json():
    assert price_json(Decimal("350")) == "350.00"


@pytest.mark.parametrize(("text", "ok"), [("evet", True), ("Tamamdır onaylıyorum", True), ("olur 👍", True),
                                          ("hayır olmaz", False), ("yarın kaçta", False), (None, False)])
def test_confirmation(text, ok):
    assert looks_like_confirmation(text) is ok


def test_free_slots_respect_bookings_duration_and_now():
    card = demo_tenant().card
    day = dt.date(2026, 12, 14)  # Pazartesi 09:00-20:00, şimdi 10:00
    b_start = dt.datetime(2026, 12, 14, 11, 0, tzinfo=IST)
    booking = Booking(tenant_id="t", customer_id=1, service_id="sac_sakal", customer_name="A", starts_at=b_start,
                      ends_at=b_start + dt.timedelta(minutes=60), price_try=Decimal(500))
    slots = compute_free_slots(card, "sac_sakal", day, IST, [booking], NOW)
    assert slots[0] == "12:00"  # 10:00 = şimdi; 10:30+60 dk 11:00 randevusuna taşar
    assert "11:00" not in slots and "11:30" not in slots
    short = compute_free_slots(card, "sac_kesimi", day, IST, [booking], NOW)
    assert short[:2] == ["10:30", "12:00"]  # 30 dk hizmet 10:30'a sığar
    assert slots[-1] == "19:00"  # 60 dk kapanışa sığmalı
    assert compute_free_slots(card, "sac_kesimi", dt.date(2026, 12, 20), IST, [], NOW) == []  # Pazar
