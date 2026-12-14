from __future__ import annotations

import pytest

from esnaf.adapters.memory import MemoryStore
from esnaf.domain.models import Tenant
from esnaf.tools.executor import ToolExecutor
from tests.conftest import NOW


@pytest.fixture
def run(store: MemoryStore, tenant: Tenant):
    def _run(name: str, args: dict, *, tenant_override: Tenant | None = None, last_user: str = "evet",
             wa_id: str = "905551112233"):
        t = tenant_override or tenant
        with store.uow(t.id) as uow:
            cust = uow.customers.get_or_create(wa_id)
            conv = uow.conversations.get_or_create(cust.id)
            ex = ToolExecutor(uow, t, cust, conv, NOW, channel_address="PNID")
            ex.last_user_text = last_user
            return ex.execute(name, args)
    return _run


def test_get_price(run):
    assert run("get_price", {"service_id": "damat_tirasi"})["price_try"] == "2500.00"
    err = run("get_price", {"service_id": "yok"})
    assert err["error"] == "unknown_service" and "sac_kesimi" in err["service_ids"]


def test_check_slots_closed_past_and_today(run):
    assert run("check_slots", {"date": "2026-12-20", "service_id": "sac_kesimi"})["closed"] is True  # Pazar
    assert run("check_slots", {"date": "2026-12-13", "service_id": "sac_kesimi"})["error"] == "past_date"
    assert run("check_slots", {"date": "2027-06-01", "service_id": "sac_kesimi"})["error"] == "too_far"
    assert run("check_slots", {"date": "15-12-2026", "service_id": "sac_kesimi"})["error"] == "invalid_date"
    today = run("check_slots", {"date": "2026-12-14", "service_id": "sac_kesimi"})
    assert today["slots"][0] == "10:30" and today["slots"][-1] == "19:30"


def test_book_slot_idempotent_and_conflicts(run, store):
    args = {"service_id": "sac_kesimi", "date": "2026-12-15", "time": "17:00", "customer_name": "Ahmet"}
    first = run("book_slot", args)
    assert first["status"] == "confirmed" and first["price_try"] == "350.00"
    again = run("book_slot", args)
    assert again["status"] == "already_booked" and again["booking_id"] == first["booking_id"]
    other = run("book_slot", {**args, "customer_name": "Mehmet"}, wa_id="905559998877")
    assert other["error"] == "slot_taken" and "17:00" not in other["alternatives"]
    slots = run("check_slots", {"date": "2026-12-15", "service_id": "sac_kesimi"})["slots"]
    assert "17:00" not in slots and "16:30" in slots
    assert run("book_slot", {**args, "time": "19:30", "service_id": "sac_sakal"})["error"] == "outside_hours"
    assert run("book_slot", {**args, "date": "2026-12-14", "time": "09:00"})["error"] == "past_time"
    alerts = [r.message for _, r in store.outbox_rows() if r.message.kind == "owner_alert"]
    assert len(alerts) == 1 and "Ahmet" in alerts[0].body


def test_book_without_confirmation_only_logs(run, caplog):
    args = {"service_id": "sac_kesimi", "date": "2026-12-16", "time": "11:00", "customer_name": "Ali"}
    assert run("book_slot", args, last_user="11 olsun")["status"] == "confirmed"
    assert "onay görünmeyen" in caplog.text


def test_iban_only_when_verified(run, tenant):
    assert run("get_iban", {})["iban"].startswith("TR00")
    unverified = tenant.model_copy(update={"iban_verified": False})
    assert run("get_iban", {}, tenant_override=unverified) == {"error": "iban_unavailable"}


def test_handoff_creates_record_and_alert(run, store):
    out = run("handoff", {"reason": "Müşteri şikayeti", "urgency": "high"})
    assert out["status"] == "handed_off"
    assert len(store.state.handoffs) == 1
    (conv,) = store.state.conversations.values()
    assert conv.status == "handoff"
    (alert,) = [r.message for _, r in store.outbox_rows()]
    assert alert.kind == "owner_alert" and alert.body.startswith("ACİL")


def test_tenant_isolation_in_memory(store, tenant, run):
    other = tenant.model_copy(update={"id": "other"})
    store.add_tenant(other)
    run("book_slot", {"service_id": "sac_kesimi", "date": "2026-12-15", "time": "12:00", "customer_name": "A"})
    slots = run("check_slots", {"date": "2026-12-15", "service_id": "sac_kesimi"}, tenant_override=other)["slots"]
    assert "12:00" in slots
