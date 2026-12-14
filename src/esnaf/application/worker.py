"""İşçi servisi: kuyruktan bir iş al, hattı çalıştır; outbox'ı kanala gönder."""

from __future__ import annotations

import logging

from esnaf.application.pipeline import HandleResult, MessagePipeline
from esnaf.ports.channel import Channel
from esnaf.ports.queue import InboundQueue, OutboxStore

log = logging.getLogger(__name__)


class WorkerService:
    def __init__(self, queue: InboundQueue, outbox: OutboxStore, pipeline: MessagePipeline, channel: Channel,
                 max_attempts: int = 5) -> None:
        self.queue = queue
        self.outbox = outbox
        self.pipeline = pipeline
        self.channel = channel
        self.max_attempts = max_attempts

    def process_one(self) -> HandleResult | None:
        """Bir gelen mesajı işler. Kuyruk boşsa None."""
        job = self.queue.claim()
        if job is None:
            return None
        try:
            result = self.pipeline.handle(job.tenant_id, job.message)
        except Exception as e:
            log.exception("iş başarısız id=%s deneme=%s", job.id, job.attempts)
            retry = None if job.attempts >= self.max_attempts else min(30 * 2 ** (job.attempts - 1), 600)
            self.queue.fail(job.id, f"{type(e).__name__}: {e}", retry)
            return HandleResult(reply=None)
        self.queue.complete(job.id)
        return result

    def dispatch_outbox(self, limit: int = 20) -> int:
        """Bekleyen giden mesajları gönderir; gönderilen sayısını döndürür (en az bir kez teslim)."""
        sent = 0
        for m in self.outbox.claim_pending(limit):
            assert m.id is not None
            try:
                provider_id = self.channel.send(m)
            except Exception as e:
                log.warning("gönderim başarısız outbox=%s: %s", m.id, e)
                self.outbox.mark_failed(m.id, f"{type(e).__name__}: {e}", retry_in_seconds=30)
                continue
            self.outbox.mark_sent(m.id, provider_id)
            sent += 1
        return sent

    def run_once(self) -> bool:
        """Bir tur: bir iş + outbox. Bir şey yapıldıysa True."""
        did = self.process_one() is not None
        return self.dispatch_outbox() > 0 or did
