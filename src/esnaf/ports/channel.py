"""Mesajlaşma kanalı portu (WhatsApp, ileride Instagram/SMS)."""

from __future__ import annotations

from typing import Protocol

from esnaf.domain.models import OutboundMessage


class Channel(Protocol):
    def send(self, message: OutboundMessage) -> str:
        """Mesajı gönderir, kanalın mesaj kimliğini döndürür. Hata durumunda istisna fırlatır."""
        ...

    def download_media(self, media_id: str, channel_address: str | None = None) -> tuple[bytes, str]:
        """Sesli mesaj gibi medyayı indirir: (içerik, mime türü)."""
        ...
