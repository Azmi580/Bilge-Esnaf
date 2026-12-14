"""Kiracılar arası altyapı portları: kanal yönlendirme, gelen kuyruk, outbox gönderimi."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel

from esnaf.domain.models import InboundMessage, OutboundMessage


class TenantRouter(Protocol):
    def resolve(self, channel: str, address: str) -> str | None:
        """Kanal adresinden (ör. WhatsApp phone_number_id) kiracı kimliği."""
        ...


class InboundJob(BaseModel):
    id: int
    tenant_id: str
    message: InboundMessage
    attempts: int


class InboundQueue(Protocol):
    def enqueue(self, tenant_id: str, message: InboundMessage) -> bool:
        """Kuyruğa ekler. Aynı mesaj kimliği zaten varsa False (tekrar teslim)."""
        ...

    def claim(self, lease_seconds: int = 300) -> InboundJob | None:
        """Sıradaki işi kiralar (FOR UPDATE SKIP LOCKED). İş yoksa None."""
        ...

    def complete(self, job_id: int) -> None: ...

    def fail(self, job_id: int, error: str, retry_in_seconds: int | None) -> None:
        """retry_in_seconds None ise iş kalıcı olarak 'failed' olur."""
        ...

    def ping(self) -> bool: ...


class OutboxStore(Protocol):
    def claim_pending(self, limit: int = 10, lease_seconds: int = 60) -> list[OutboundMessage]: ...

    def mark_sent(self, message_id: int, provider_id: str | None) -> None: ...

    def mark_failed(self, message_id: int, error: str, retry_in_seconds: int | None) -> None: ...
