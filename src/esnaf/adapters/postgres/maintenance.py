"""KVKK bakım işleri: saklama süresi temizliği ve kişi bazlı silme (docs/kvkk.md)."""

from __future__ import annotations

from sqlalchemy import Engine, text

from esnaf.adapters.postgres.db import PgUnitOfWork


def purge_expired(owner_engine: Engine, message_days: int = 180, queue_days: int = 7) -> dict[str, int]:
    """Süresi dolan kayıtları siler. RLS'i atlayabilen bakım rolüyle (sahip/süper kullanıcı) çalışır."""
    out: dict[str, int] = {}
    with owner_engine.begin() as c:
        out["messages"] = c.execute(text(
            "DELETE FROM messages WHERE created_at < now() - make_interval(days => :d)"), {"d": message_days}).rowcount
        out["inbound_queue"] = c.execute(text(
            "DELETE FROM inbound_queue WHERE status IN ('done', 'failed') "
            "AND updated_at < now() - make_interval(days => :d)"), {"d": queue_days}).rowcount
        out["outbox"] = c.execute(text(
            "DELETE FROM outbox WHERE status IN ('sent', 'failed') "
            "AND created_at < now() - make_interval(days => :d)"), {"d": queue_days}).rowcount
    return out


def forget_customer(app_engine: Engine, tenant_id: str, wa_id: str) -> int:
    """Bir müşterinin bu kiracıdaki tüm verisini siler (silme talebi). Silinen müşteri sayısını döndürür."""
    with PgUnitOfWork(app_engine, tenant_id) as uow:
        c = uow.conn
        n = c.execute(text("DELETE FROM customers WHERE tenant_id = :t AND wa_id = :w"),  # CASCADE: sohbet,
                      {"t": uow.tenant_id, "w": wa_id}).rowcount               # mesaj, randevu, devir
        c.execute(text("DELETE FROM inbound_queue WHERE tenant_id = :t AND ordering_key = :w"),
                  {"t": uow.tenant_id, "w": wa_id})
        c.execute(text("DELETE FROM outbox WHERE tenant_id = :t AND recipient = :w"),
                  {"t": uow.tenant_id, "w": wa_id})
    return int(n)
