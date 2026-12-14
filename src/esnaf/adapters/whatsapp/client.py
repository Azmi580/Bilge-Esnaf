"""WhatsApp Cloud API ile mesaj gönderme ve medya indirme (httpx).

Not: 24 saatlik müşteri hizmeti penceresi dışında işletmeden başlayan
mesajlar (ör. işletme sahibine devir bildirimi) onaylı şablon gerektirir.
Şimdilik serbest metin gönderilir; şablon desteği TODO (docs/architecture.md).
"""

from __future__ import annotations

import httpx

from esnaf.domain.models import OutboundMessage


class WhatsAppCloudClient:
    def __init__(self, access_token: str, default_phone_number_id: str | None = None,
                 api_version: str = "v21.0", base_url: str = "https://graph.facebook.com",
                 timeout_s: float = 15.0, client: httpx.Client | None = None) -> None:
        self.default_phone_number_id = default_phone_number_id
        self.client = client or httpx.Client(
            base_url=f"{base_url.rstrip('/')}/{api_version}",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=timeout_s,
        )

    def send(self, message: OutboundMessage) -> str:
        pnid = message.channel_address or self.default_phone_number_id
        if not pnid:
            raise ValueError("gönderen phone_number_id yok")
        body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": message.recipient,
                "type": "text", "text": {"preview_url": False, "body": message.body[:4096]}}
        r = self.client.post(f"/{pnid}/messages", json=body)
        r.raise_for_status()
        return str(r.json()["messages"][0]["id"])

    def download_media(self, media_id: str, channel_address: str | None = None) -> tuple[bytes, str]:
        meta = self.client.get(f"/{media_id}")
        meta.raise_for_status()
        info = meta.json()
        data = self.client.get(info["url"])  # mutlak URL; aynı yetki başlığı gerekir
        data.raise_for_status()
        return data.content, str(info.get("mime_type", "application/octet-stream"))
