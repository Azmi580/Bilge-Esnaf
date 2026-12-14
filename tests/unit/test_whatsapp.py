from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from esnaf.adapters.whatsapp.webhook import (
    build_text_payload,
    parse_webhook,
    sign,
    verify_handshake,
    verify_signature,
)
from esnaf.config import Settings
from esnaf.domain.errors import InvalidSignature
from esnaf.domain.models import InboundKind
from esnaf.entrypoints.api import create_app
from esnaf.entrypoints.bootstrap import build_container
from esnaf.seed import DEMO_PHONE_NUMBER_ID

SECRET = "gizli"


def test_signature_ok_and_tampered():
    body = b'{"a":1}'
    verify_signature(body, sign(body, SECRET), SECRET)
    with pytest.raises(InvalidSignature):
        verify_signature(body + b" ", sign(body, SECRET), SECRET)
    with pytest.raises(InvalidSignature):
        verify_signature(body, None, SECRET)
    with pytest.raises(InvalidSignature):
        verify_signature(body, sign(body, "baska"), SECRET)


def test_handshake():
    assert verify_handshake("subscribe", "tok", "123", "tok") == "123"
    assert verify_handshake("subscribe", "yanlis", "123", "tok") is None
    assert verify_handshake(None, "tok", "123", "tok") is None


def test_parse_text_audio_interactive_and_status():
    p = build_text_payload("PN", "905551112233", "merhaba", "wamid.1", "Ali")
    value = p["entry"][0]["changes"][0]["value"]
    value["messages"] += [
        {"from": "905551112233", "id": "wamid.2", "timestamp": "1765700000", "type": "audio",
         "audio": {"id": "MEDIA1", "mime_type": "audio/ogg; codecs=opus", "voice": True}},
        {"from": "905551112233", "id": "wamid.3", "timestamp": "1765700000", "type": "interactive",
         "interactive": {"type": "button_reply", "button_reply": {"id": "b1", "title": "Evet"}}},
        {"from": "905551112233", "id": "wamid.4", "timestamp": "1765700000", "type": "sticker", "sticker": {}},
    ]
    msgs = parse_webhook(p)
    assert [m.kind for m in msgs] == [InboundKind.TEXT, InboundKind.AUDIO, InboundKind.TEXT, InboundKind.UNSUPPORTED]
    assert msgs[0].sender_name == "Ali" and msgs[0].channel_address == "PN"
    assert msgs[1].media_id == "MEDIA1" and msgs[2].text == "Evet"
    status_only = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "PN"}, "statuses": [{"id": "wamid.1", "status": "read"}]}}]}]}
    assert parse_webhook(status_only) == []


@pytest.fixture
def client():
    s = Settings(whatsapp_app_secret=SECRET, whatsapp_verify_token="tok", _env_file=None)
    container = build_container(s, memory=True)
    with TestClient(create_app(container)) as c:
        c.container = container  # type: ignore[attr-defined]
        yield c


def test_api_health_and_verify(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200
    ok = client.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "tok",
                                                 "hub.challenge": "42"})
    assert ok.status_code == 200 and ok.text == "42"
    assert client.get("/webhook/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "x",
                                                   "hub.challenge": "42"}).status_code == 403


def test_api_webhook_signature_and_dedupe(client):
    body = json.dumps(build_text_payload(DEMO_PHONE_NUMBER_ID, "905551112233", "merhaba", "wamid.X")).encode()
    assert client.post("/webhook/whatsapp", content=body,
                       headers={"X-Hub-Signature-256": sign(body, "yanlis")}).status_code == 401
    h = {"X-Hub-Signature-256": sign(body, SECRET)}
    assert client.post("/webhook/whatsapp", content=body, headers=h).json() == {"queued": 1}
    assert client.post("/webhook/whatsapp", content=body, headers=h).json() == {"queued": 0}
    unknown = json.dumps(build_text_payload("BILINMEYEN", "905551112233", "x", "wamid.Y")).encode()
    assert client.post("/webhook/whatsapp", content=unknown,
                       headers={"X-Hub-Signature-256": sign(unknown, SECRET)}).json() == {"queued": 0}
    result = client.container.worker.process_one()
    assert result and result.reply and "hoş geldiniz" in result.reply
