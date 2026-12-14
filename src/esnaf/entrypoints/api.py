"""HTTP girişi (FastAPI): WhatsApp webhook'u ve sağlık uçları.

Webhook hızlı döner: imzayı doğrular, mesajı kuyruğa yazar, 200 verir.
Asıl iş (LLM, araçlar) işçide (worker) yapılır.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool

from esnaf.adapters.whatsapp.webhook import parse_webhook, verify_handshake, verify_signature
from esnaf.config import get_settings
from esnaf.domain.errors import InvalidSignature
from esnaf.entrypoints.bootstrap import Container, build_container, configure_logging

log = logging.getLogger(__name__)


def create_app(container: Container | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if getattr(app.state, "container", None) is None:
            s = get_settings()
            configure_logging(s.log_level)
            app.state.container = build_container(s)
        yield

    app = FastAPI(title="esnaf-asistani", version="0.1.0", lifespan=lifespan)
    app.state.container = container

    def c(request: Request) -> Container:
        return request.app.state.container

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request) -> JSONResponse:
        ok = c(request).queue.ping()
        return JSONResponse({"status": "ok" if ok else "db_unavailable"}, status_code=200 if ok else 503)

    @app.get("/webhook/whatsapp")
    def verify(request: Request) -> PlainTextResponse:
        q = request.query_params
        s = c(request).settings
        challenge = verify_handshake(q.get("hub.mode"), q.get("hub.verify_token"), q.get("hub.challenge"),
                                     s.whatsapp_verify_token.get_secret_value())
        if challenge is None:
            raise HTTPException(status_code=403, detail="doğrulama başarısız")
        return PlainTextResponse(challenge)

    @app.post("/webhook/whatsapp")
    async def receive(request: Request) -> dict[str, int]:
        container = c(request)
        body = await request.body()
        try:
            verify_signature(body, request.headers.get("X-Hub-Signature-256"),
                             container.settings.whatsapp_app_secret.get_secret_value())
        except InvalidSignature as e:
            log.warning("webhook imzası reddedildi: %s", e)
            raise HTTPException(status_code=401, detail="geçersiz imza") from e
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail="geçersiz JSON") from e

        def enqueue_all() -> int:
            queued = 0
            for msg in parse_webhook(payload):
                tenant_id = container.queue.resolve(msg.channel, msg.channel_address)
                if tenant_id is None:
                    log.warning("bilinmeyen kanal adresi: %s", msg.channel_address)
                    continue
                queued += int(container.queue.enqueue(tenant_id, msg))
            return queued

        # Kuyruk hatası 5xx döner; Meta webhook'u yeniden dener (tekilleştirme mesaj kimliğiyle).
        return {"queued": await run_in_threadpool(enqueue_all)}

    return app
