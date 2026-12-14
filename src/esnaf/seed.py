"""Demo kiracı: "Usta Berber Moda" (Kadıköy, İstanbul). Bilgiler örnektir, gerçek değildir."""

from __future__ import annotations

import json
from decimal import Decimal

from sqlalchemy import Engine, text

from esnaf.adapters.memory import MemoryStore
from esnaf.domain.models import Tenant
from esnaf.domain.shop import DayHours, Service, ShopCard

DEMO_TENANT_ID = "00000000-0000-4000-8000-000000000001"
DEMO_PHONE_NUMBER_ID = "DEMO_PHONE_NUMBER_ID"
DEMO_OWNER_WA_ID = "905550000001"  # sahte numara
# DEMO IBAN: gerçek bir hesap DEĞİLDİR, sadece akışı göstermek içindir.
DEMO_IBAN = "TR00 0000 0000 0000 0000 0000 00"

_weekday: DayHours | None = DayHours(open="09:00", close="20:00")


def demo_tenant() -> Tenant:
    card = ShopCard(
        tenant_id=DEMO_TENANT_ID,
        name="Usta Berber Moda",
        kind="berber",
        address="Caferağa Mah. Moda Cad. No: 12, Kadıköy/İstanbul",
        directions="Kadıköy iskelesinden Moda yönüne 10 dakika yürüme; Moda Parkı'na 2 dakika.",
        parking="Dükkan önünde park yeri yok; yakındaki ücretli otoparkı kullanabilirsiniz.",
        hours=[*[_weekday] * 5, DayHours(open="09:00", close="21:00"), None],
        services=[
            Service(id="sac_kesimi", name="Saç Kesimi", duration_min=30, price_try=Decimal("350")),
            Service(id="sakal_tirasi", name="Sakal Tıraşı", duration_min=30, price_try=Decimal("200")),
            Service(id="sac_sakal", name="Saç ve Sakal", duration_min=60, price_try=Decimal("500")),
            Service(id="cocuk_sac_kesimi", name="Çocuk Saç Kesimi", duration_min=30, price_try=Decimal("250")),
            Service(id="cilt_bakimi", name="Cilt Bakımı", duration_min=30, price_try=Decimal("300")),
            Service(id="damat_tirasi", name="Damat Tıraşı", duration_min=120, price_try=Decimal("2500")),
        ],
        payment="Nakit, kredi kartı ve havale/EFT kabul edilir.",
        policy="Randevuya 10 dakikadan fazla geç kalınırsa sıradaki müşteri alınır. İptal için en az 2 saat önce "
               "haber veriniz.",
        campaign="Salı günleri öğrencilere saç kesiminde ücretsiz yıkama.",
        extra="Çay ve kahve ikramımızdır. Dükkanda tek usta çalışmaktadır.",
        slot_minutes=30,
    )
    return Tenant(id=DEMO_TENANT_ID, slug="usta-berber-moda", card=card, owner_wa_id=DEMO_OWNER_WA_ID,
                  iban=DEMO_IBAN, iban_holder="DEMO - Usta Berber Moda (gerçek hesap değil)", iban_verified=True)


def seed_memory(store: MemoryStore) -> Tenant:
    t = demo_tenant()
    store.add_tenant(t, DEMO_PHONE_NUMBER_ID)
    return t


def seed_postgres(engine: Engine, tenant: Tenant | None = None, phone_number_id: str = DEMO_PHONE_NUMBER_ID) -> Tenant:
    """Kiracıyı ve hizmetlerini ekler/günceller (tekrar çalıştırılabilir). Uygulama rolüyle çalışır."""
    t = tenant or demo_tenant()
    card = t.card
    profile = card.model_dump(mode="json", exclude={"tenant_id", "name", "kind", "services"})
    with engine.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": t.id})
        c.execute(text(
            "INSERT INTO tenants (id, slug, name, kind, profile, timezone, owner_wa_id, iban, iban_holder, "
            "iban_verified) VALUES (:id, :slug, :name, :kind, CAST(:profile AS jsonb), :tz, :owner, :iban, "
            ":holder, :verified) ON CONFLICT (id) DO UPDATE SET slug = EXCLUDED.slug, name = EXCLUDED.name, "
            "kind = EXCLUDED.kind, profile = EXCLUDED.profile, timezone = EXCLUDED.timezone, "
            "owner_wa_id = EXCLUDED.owner_wa_id, iban = EXCLUDED.iban, iban_holder = EXCLUDED.iban_holder, "
            "iban_verified = EXCLUDED.iban_verified"),
            {"id": t.id, "slug": t.slug, "name": card.name, "kind": card.kind,
             "profile": json.dumps(profile, ensure_ascii=False), "tz": t.timezone, "owner": t.owner_wa_id,
             "iban": t.iban, "holder": t.iban_holder, "verified": t.iban_verified})
        for i, s in enumerate(card.services):
            c.execute(text(
                "INSERT INTO services (tenant_id, id, name, duration_min, price_try, sort_order) "
                "VALUES (:t, :id, :name, :d, :p, :o) ON CONFLICT (tenant_id, id) DO UPDATE SET "
                "name = EXCLUDED.name, duration_min = EXCLUDED.duration_min, price_try = EXCLUDED.price_try, "
                "sort_order = EXCLUDED.sort_order, active = true"),
                {"t": t.id, "id": s.id, "name": s.name, "d": s.duration_min, "p": s.price_try, "o": i})
        c.execute(text(
            "INSERT INTO channel_routes (channel, address, tenant_id) VALUES ('whatsapp', :a, :t) "
            "ON CONFLICT (channel, address) DO UPDATE SET tenant_id = EXCLUDED.tenant_id"),
            {"a": phone_number_id, "t": t.id})
    return t
