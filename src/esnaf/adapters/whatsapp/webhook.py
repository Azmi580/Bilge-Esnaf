"""WhatsApp Cloud API webhook: imza doğrulama, GET el sıkışma, yük ayrıştırma."""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
from typing import Any

from esnaf.domain.errors import InvalidSignature
from esnaf.domain.models import InboundKind, InboundMessage


def sign(body: bytes, app_secret: str) -> str:
    """X-Hub-Signature-256 başlığının beklenen değeri ('sha256=<hex>')."""
    return "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(body: bytes, header: str | None, app_secret: str) -> None:
    """Ham gövde üzerinden HMAC-SHA256 doğrular; sabit zamanlı karşılaştırma."""
    if not header or not header.startswith("sha256="):
        raise InvalidSignature("imza başlığı yok")
    if not hmac.compare_digest(sign(body, app_secret), header):
        raise InvalidSignature("imza tutmadı")


def verify_handshake(mode: str | None, token: str | None, challenge: str | None, verify_token: str) -> str | None:
    """Meta'nın GET doğrulaması: uygunsa challenge döner, değilse None."""
    if mode == "subscribe" and token is not None and challenge is not None:
        if hmac.compare_digest(token.encode(), verify_token.encode()):
            return challenge
    return None


def _text_of(msg: dict[str, Any]) -> tuple[InboundKind, str | None, str | None]:
    kind = msg.get("type")
    if kind == "text":
        return InboundKind.TEXT, msg.get("text", {}).get("body", ""), None
    if kind == "audio":
        return InboundKind.AUDIO, None, msg.get("audio", {}).get("id")
    if kind == "button":  # şablon butonu
        return InboundKind.TEXT, msg.get("button", {}).get("text", ""), None
    if kind == "interactive":  # liste / hızlı cevap
        inter = msg.get("interactive", {})
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return InboundKind.TEXT, reply.get("title", ""), None
    return InboundKind.UNSUPPORTED, None, None


def parse_webhook(payload: dict[str, Any]) -> list[InboundMessage]:
    """Webhook gövdesindeki müşteri mesajlarını çıkarır. Durum (status) bildirimlerini yok sayar."""
    out: list[InboundMessage] = []
    if payload.get("object") != "whatsapp_business_account":
        return out
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            address = value.get("metadata", {}).get("phone_number_id")
            names = {c.get("wa_id"): c.get("profile", {}).get("name") for c in value.get("contacts", [])}
            for msg in value.get("messages", []):
                if not address or "id" not in msg or "from" not in msg:
                    continue
                kind, text, media_id = _text_of(msg)
                try:
                    ts = dt.datetime.fromtimestamp(int(msg.get("timestamp", "0")), dt.UTC)
                except (TypeError, ValueError):
                    ts = dt.datetime.now(dt.UTC)
                out.append(InboundMessage(
                    channel="whatsapp", channel_address=address, external_id=msg["id"], sender=msg["from"],
                    sender_name=names.get(msg["from"]), kind=kind, text=text, media_id=media_id, timestamp=ts,
                ))
    return out


def build_text_payload(phone_number_id: str, sender: str, text: str, message_id: str,
                       sender_name: str | None = None) -> dict[str, Any]:
    """Test ve CLI için sahte bir metin webhook gövdesi üretir (Meta'nın biçimiyle)."""
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "DEMO_WABA",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "905000000000", "phone_number_id": phone_number_id},
                    "contacts": [{"profile": {"name": sender_name or "Müşteri"}, "wa_id": sender}],
                    "messages": [{"from": sender, "id": message_id,
                                  "timestamp": str(int(dt.datetime.now(dt.UTC).timestamp())),
                                  "type": "text", "text": {"body": text}}],
                },
            }],
        }],
    }
