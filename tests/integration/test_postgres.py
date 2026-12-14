"""Postgres entegrasyonu: RLS yalıtımı, çakışma kısıtı, kuyruk ve uçtan uca hat."""

from __future__ import annotations

import datetime as dt

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from esnaf.adapters.llm_fake import FakeLLM
from esnaf.adapters.postgres.db import PgUnitOfWork, uow_factory
from esnaf.adapters.postgres.queue import PgQueue
from esnaf.application.pipeline import MessagePipeline
from esnaf.application.worker import WorkerService
from esnaf.domain.errors import SlotUnavailable
from esnaf.domain.models import Booking, InboundKind, InboundMessage
from esnaf.seed import DEMO_PHONE_NUMBER_ID, demo_tenant, seed_postgres
from tests.conftest import IST, NOW

pytestmark = pytest.mark.integration

OTHER_ID = "00000000-0000-4000-8000-000000000002"


def _two_tenants(app):
    a = seed_postgres(app)
    other = demo_tenant()
    other = other.model_copy(update={"id": OTHER_ID, "slug": "baska-kuafor",
                                     "card": other.card.model_copy(update={"tenant_id": OTHER_ID,
                                                                           "name": "Başka Kuaför"})})
    b = seed_postgres(app, other, phone_number_id="OTHER_PHONE")
    return a, b


def test_app_role_is_not_superuser(pg):
    _, app = pg
    with app.connect() as c:
        row = c.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
    assert tuple(row) == (False, False)


def test_rls_isolates_tenants(pg):
    _, app = pg
    a, b = _two_tenants(app)
    start = dt.datetime(2026, 12, 15, 11, 0, tzinfo=IST)
    with PgUnitOfWork(app, a.id) as uow:
        cust = uow.customers.get_or_create("905551112233")
        uow.bookings.add(Booking(tenant_id=a.id, customer_id=cust.id, service_id="sac_kesimi", customer_name="Ali",
                                 starts_at=start, ends_at=start + dt.timedelta(minutes=30), price_try=350))
    with PgUnitOfWork(app, b.id) as uow:
        assert uow.tenants.get().card.name == "Başka Kuaför"
        assert uow.bookings.list_between(start - dt.timedelta(days=1), start + dt.timedelta(days=1)) == []
        n = uow.conn.execute(text("SELECT count(*) FROM customers")).scalar()
        assert n == 0
        # Aynı saat B için boş: çakışma kısıtı kiracı bazlı
        cust_b = uow.customers.get_or_create("905551112233")
        uow.bookings.add(Booking(tenant_id=b.id, customer_id=cust_b.id, service_id="sac_kesimi",
                                 customer_name="Ayşe", starts_at=start, ends_at=start + dt.timedelta(minutes=30),
                                 price_try=350))
    # Kiracı ayarlanmamış bağlantı hiçbir satır görmez
    with app.connect() as c:
        assert c.execute(text("SELECT count(*) FROM bookings")).scalar() == 0
        assert c.execute(text("SELECT count(*) FROM tenants")).scalar() == 0


def test_rls_rejects_cross_tenant_write(pg):
    _, app = pg
    a, b = _two_tenants(app)
    with pytest.raises(DBAPIError) as ei, PgUnitOfWork(app, a.id) as uow:
        uow.conn.execute(text("INSERT INTO customers (tenant_id, wa_id) VALUES (:t, 'x')"), {"t": b.id})
    assert "row-level security" in str(ei.value)


def test_overlap_rejected_without_breaking_transaction(pg):
    _, app = pg
    a = seed_postgres(app)
    start = dt.datetime(2026, 12, 15, 11, 0, tzinfo=IST)
    with PgUnitOfWork(app, a.id) as uow:
        c = uow.customers.get_or_create("905551112233")
        uow.bookings.add(Booking(tenant_id=a.id, customer_id=c.id, service_id="sac_sakal", customer_name="Ali",
                                 starts_at=start, ends_at=start + dt.timedelta(minutes=60), price_try=500))
        with pytest.raises(SlotUnavailable):
            later = start + dt.timedelta(minutes=30)
            uow.bookings.add(Booking(tenant_id=a.id, customer_id=c.id, service_id="sac_kesimi", customer_name="Ali",
                                     starts_at=later, ends_at=later + dt.timedelta(minutes=30), price_try=350))
        # Savepoint sayesinde işlem hâlâ kullanılabilir
        assert len(uow.bookings.list_between(start, start + dt.timedelta(hours=2))) == 1


def _msg(ext: str, text_: str, sender: str = "905551112233") -> InboundMessage:
    return InboundMessage(channel_address=DEMO_PHONE_NUMBER_ID, external_id=ext, sender=sender,
                          kind=InboundKind.TEXT, text=text_)


def test_queue_dedupe_and_per_sender_order(pg):
    _, app = pg
    a = seed_postgres(app)
    q = PgQueue(app)
    assert q.resolve("whatsapp", DEMO_PHONE_NUMBER_ID) == a.id
    assert q.enqueue(a.id, _msg("m1", "bir")) is True
    assert q.enqueue(a.id, _msg("m1", "bir")) is False  # tekrar teslim
    assert q.enqueue(a.id, _msg("m2", "iki")) is True
    assert q.enqueue(a.id, _msg("m3", "başka", sender="905559998877")) is True
    first = q.claim()
    second = q.claim()
    assert first and first.message.external_id == "m1"
    # m2 aynı müşteriden; m1 bitmeden alınmaz -> sıradaki m3
    assert second and second.message.external_id == "m3"
    assert q.claim() is None
    q.complete(first.id)
    third = q.claim()
    assert third and third.message.external_id == "m2"


def test_end_to_end_pipeline_on_postgres(pg):
    from esnaf.adapters.console import ConsoleChannel
    from esnaf.ports.clock import FixedClock

    _, app = pg
    a = seed_postgres(app)
    q = PgQueue(app)
    channel = ConsoleChannel(printer=lambda *_: None)
    pipeline = MessagePipeline(uow_factory(app), FakeLLM(), channel=channel, clock=FixedClock(NOW))
    worker = WorkerService(q, q, pipeline, channel)
    q.enqueue(a.id, _msg("w1", "saç kesimi ne kadar"))
    result = worker.process_one()
    assert result and result.reply == "Saç Kesimi ücretimiz 350,00 TL. Randevu ister misiniz?"
    assert result.tool_calls == ["get_price"]
    assert worker.dispatch_outbox() == 1
    assert channel.sent[0].body == result.reply
    # Aynı mesaj ikinci kez kuyruğa girerse hat tekrar işlemez
    with PgUnitOfWork(app, a.id) as uow:
        assert uow.conversations.has_inbound("w1")
        assert [m.role for m in uow.conversations.recent_messages(1, 10)] == ["user", "assistant", "tool",
                                                                            "assistant"]
    again = pipeline.handle(a.id, _msg("w1", "saç kesimi ne kadar"))
    assert again.duplicate


def test_full_booking_flow_on_postgres(pg):
    from esnaf.ports.clock import FixedClock

    _, app = pg
    a = seed_postgres(app)
    pipeline = MessagePipeline(uow_factory(app), FakeLLM(), clock=FixedClock(NOW))
    replies = [pipeline.handle(a.id, _msg(f"b{i}", t)).reply for i, t in enumerate(
        ["yarın saç kesimi için yer var mı", "17:00 olsun adım Ahmet", "evet onaylıyorum"])]
    assert "Randevunuz oluşturuldu" in (replies[-1] or "")
    with PgUnitOfWork(app, a.id) as uow:
        day = dt.datetime(2026, 12, 15, tzinfo=IST)
        (b,) = uow.bookings.list_between(day, day + dt.timedelta(days=1))
        assert b.customer_name == "Ahmet" and b.starts_at.astimezone(IST).hour == 17
        n = uow.conn.execute(text("SELECT count(*) FROM outbox WHERE kind = 'owner_alert'")).scalar()
        assert n == 1


def test_forget_customer_and_purge(pg):
    from esnaf.adapters.postgres.maintenance import forget_customer, purge_expired
    from esnaf.ports.clock import FixedClock

    owner, app = pg
    a = seed_postgres(app)
    pipeline = MessagePipeline(uow_factory(app), FakeLLM(), clock=FixedClock(NOW))
    pipeline.handle(a.id, _msg("f1", "merhaba"))
    pipeline.handle(a.id, _msg("f2", "merhaba", sender="905559998877"))
    assert forget_customer(app, a.id, "905551112233") == 1
    with owner.connect() as c:
        assert c.execute(text("SELECT count(*) FROM customers")).scalar() == 1
        assert c.execute(text("SELECT count(*) FROM outbox WHERE recipient = '905551112233'")).scalar() == 0
        c.execute(text("UPDATE messages SET created_at = now() - interval '200 days'"))
        c.commit()
    assert purge_expired(owner, message_days=180)["messages"] == 2
