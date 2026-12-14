"""Konsol kanalı: CLI demosunda giden mesajları ekrana basar."""

from __future__ import annotations

import itertools

from esnaf.domain.models import OutboundMessage


class ConsoleChannel:
    def __init__(self, printer=print) -> None:
        self.printer = printer
        self.sent: list[OutboundMessage] = []
        self._ids = itertools.count(1)

    def send(self, message: OutboundMessage) -> str:
        self.sent.append(message)
        prefix = "[işletme sahibine] " if message.kind == "owner_alert" else ""
        self.printer(f"{prefix}bot> {message.body}")
        return f"console.{next(self._ids)}"

    def download_media(self, media_id: str, channel_address: str | None = None) -> tuple[bytes, str]:
        raise NotImplementedError("konsol kanalında medya yok")


class LoggingChannel:
    """Gerçek gönderim kapalıyken (ESNAF_WHATSAPP_SEND=false): mesajı maskeli olarak loglar."""

    def __init__(self) -> None:
        import logging

        self.log = logging.getLogger("esnaf.outbound")
        self._ids = itertools.count(1)

    def send(self, message: OutboundMessage) -> str:
        from esnaf.guardrails.pii import mask_pii

        self.log.info("GÖNDERİLMEDİ (demo) kind=%s to=%s body=%r", message.kind, mask_pii(message.recipient),
                      mask_pii(message.body))
        return f"log.{next(self._ids)}"

    def download_media(self, media_id: str, channel_address: str | None = None) -> tuple[bytes, str]:
        raise NotImplementedError("demo kanalında medya indirilemez")
