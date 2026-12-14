"""Postgres tabanlı gelen kuyruk ve outbox (FOR UPDATE SKIP LOCKED). Redis gerekmez (ADR 0002)."""

from __future__ import annotations

from sqlalchemy import Engine, text

from esnaf.domain.models import InboundMessage, OutboundMessage
from esnaf.ports.queue import InboundJob

_CLAIM = text("""
UPDATE inbound_queue q
   SET status = 'processing', attempts = attempts + 1, updated_at = now(),
       visible_at = now() + make_interval(secs => :lease)
 WHERE q.id = (
    SELECT c.id FROM inbound_queue c
     WHERE c.status IN ('queued', 'processing') AND c.visible_at <= now()
       -- aynı müşterinin daha eski, bitmemiş mesajı varsa bekle (sıra korunur)
       AND NOT EXISTS (
           SELECT 1 FROM inbound_queue p
            WHERE p.tenant_id = c.tenant_id AND p.ordering_key = c.ordering_key
              AND p.id < c.id AND p.status IN ('queued', 'processing'))
     ORDER BY c.id
     FOR UPDATE SKIP LOCKED
     LIMIT 1)
RETURNING q.id, q.tenant_id, q.payload, q.attempts
""")

_CLAIM_OUTBOX = text("""
UPDATE outbox o
   SET status = 'sending', attempts = attempts + 1, next_attempt_at = now() + make_interval(secs => :lease)
 WHERE o.id IN (
    SELECT id FROM outbox
     WHERE status IN ('pending', 'sending') AND next_attempt_at <= now()
     ORDER BY id
     FOR UPDATE SKIP LOCKED
     LIMIT :n)
RETURNING o.id, o.tenant_id, o.channel, o.channel_address, o.recipient, o.kind, o.body
""")


class PgQueue:
    """TenantRouter + InboundQueue + OutboxStore. Bu tablolar RLS dışındadır (kiracılar arası işçi)."""

    def __init__(self, engine: Engine, max_outbox_attempts: int = 5) -> None:
        self.engine = engine
        self.max_outbox_attempts = max_outbox_attempts

    # TenantRouter
    def resolve(self, channel: str, address: str) -> str | None:
        with self.engine.connect() as c:
            v = c.execute(text("SELECT tenant_id FROM channel_routes WHERE channel = :c AND address = :a"),
                          {"c": channel, "a": address}).scalar()
        return str(v) if v else None

    # InboundQueue
    def enqueue(self, tenant_id: str, message: InboundMessage) -> bool:
        with self.engine.begin() as c:
            row = c.execute(text(
                "INSERT INTO inbound_queue (tenant_id, channel, external_id, ordering_key, payload) "
                "VALUES (:t, :ch, :e, :k, CAST(:p AS jsonb)) ON CONFLICT (channel, external_id) DO NOTHING "
                "RETURNING id"),
                {"t": tenant_id, "ch": message.channel, "e": message.external_id, "k": message.sender,
                 "p": message.model_dump_json()}).first()
        return row is not None

    def claim(self, lease_seconds: int = 300) -> InboundJob | None:
        with self.engine.begin() as c:
            row = c.execute(_CLAIM, {"lease": lease_seconds}).mappings().first()
        if row is None:
            return None
        return InboundJob(id=row["id"], tenant_id=str(row["tenant_id"]),
                          message=InboundMessage.model_validate(row["payload"]), attempts=row["attempts"])

    def complete(self, job_id: int) -> None:
        with self.engine.begin() as c:
            c.execute(text("UPDATE inbound_queue SET status = 'done', updated_at = now() WHERE id = :i"),
                      {"i": job_id})

    def fail(self, job_id: int, error: str, retry_in_seconds: int | None) -> None:
        with self.engine.begin() as c:
            if retry_in_seconds is None:
                c.execute(text("UPDATE inbound_queue SET status = 'failed', last_error = :e, updated_at = now() "
                               "WHERE id = :i"), {"i": job_id, "e": error[:2000]})
            else:
                c.execute(text("UPDATE inbound_queue SET status = 'queued', last_error = :e, updated_at = now(), "
                               "visible_at = now() + make_interval(secs => :r) WHERE id = :i"),
                          {"i": job_id, "e": error[:2000], "r": retry_in_seconds})

    def ping(self) -> bool:
        try:
            with self.engine.connect() as c:
                return c.execute(text("SELECT 1")).scalar() == 1
        except Exception:
            return False

    # OutboxStore
    def claim_pending(self, limit: int = 10, lease_seconds: int = 60) -> list[OutboundMessage]:
        with self.engine.begin() as c:
            rows = c.execute(_CLAIM_OUTBOX, {"n": limit, "lease": lease_seconds}).mappings().all()
        return [OutboundMessage(id=r["id"], tenant_id=str(r["tenant_id"]), channel=r["channel"],
                                channel_address=r["channel_address"], recipient=r["recipient"], kind=r["kind"],
                                body=r["body"]) for r in rows]

    def peek_outbox(self, tenant_id: str, after_id: int = 0) -> list[OutboundMessage]:
        """Demo/CLI için: bu kiracının after_id'den sonraki giden mesajları (durumdan bağımsız)."""
        with self.engine.connect() as c:
            rows = c.execute(text(
                "SELECT id, tenant_id, channel, channel_address, recipient, kind, body FROM outbox "
                "WHERE tenant_id = :t AND id > :a ORDER BY id"), {"t": tenant_id, "a": after_id}).mappings().all()
        return [OutboundMessage(**{**dict(r), "tenant_id": str(r["tenant_id"])}) for r in rows]

    def mark_sent(self, message_id: int, provider_id: str | None) -> None:
        with self.engine.begin() as c:
            c.execute(text("UPDATE outbox SET status = 'sent', sent_at = now(), provider_id = :p WHERE id = :i"),
                      {"i": message_id, "p": provider_id})

    def mark_failed(self, message_id: int, error: str, retry_in_seconds: int | None) -> None:
        with self.engine.begin() as c:
            c.execute(text(
                "UPDATE outbox SET last_error = :e, "
                "status = CASE WHEN CAST(:r AS int) IS NULL OR attempts >= :max THEN 'failed' ELSE 'pending' END, "
                "next_attempt_at = now() + make_interval(secs => COALESCE(CAST(:r AS int), 0)) WHERE id = :i"),
                {"i": message_id, "e": error[:2000], "r": retry_in_seconds, "max": self.max_outbox_attempts})
