"""Komut satırı: `esnaf chat | seed | migrate`.

`esnaf chat --memory` hiçbir servis gerektirmez (bellek içi depo + FakeLLM).
`esnaf chat` Postgres'e bağlanır; işi kendisi işler, compose'taki işçi de alabilir.
Her iki durumda da girdiler sahte WhatsApp webhook gövdesine çevrilip aynı
ayrıştırma -> kuyruk -> hat yolundan geçer.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

import typer

from esnaf.adapters.whatsapp.webhook import build_text_payload, parse_webhook, sign
from esnaf.config import get_settings
from esnaf.entrypoints.bootstrap import build_container, configure_logging
from esnaf.seed import DEMO_PHONE_NUMBER_ID

app = typer.Typer(add_completion=False, help="esnaf-asistani komutları")


def _repo_root() -> Path:
    for p in (Path.cwd(), *Path(__file__).resolve().parents):
        if (p / "alembic.ini").exists():
            return p
    raise typer.BadParameter("alembic.ini bulunamadı")


@app.command()
def migrate(revision: str = "head") -> None:
    """Alembic göçlerini çalıştırır (ESNAF_MIGRATION_DATABASE_URL ile, sahip rolü)."""
    from alembic import command
    from alembic.config import Config

    root = _repo_root()
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    command.upgrade(cfg, revision)
    typer.echo(f"göç tamam: {revision}")


@app.command()
def seed() -> None:
    """Demo kiracıyı (Usta Berber Moda) veritabanına ekler."""
    from esnaf.adapters.postgres.db import make_engine
    from esnaf.seed import seed_postgres

    t = seed_postgres(make_engine(get_settings().database_url))
    typer.echo(f"demo kiracı hazır: {t.card.name} ({t.id})")


@app.command()
def purge(message_days: int = 180, queue_days: int = 7) -> None:
    """Saklama süresi dolan mesaj/kuyruk kayıtlarını siler (bakım rolüyle)."""
    from esnaf.adapters.postgres.db import make_engine
    from esnaf.adapters.postgres.maintenance import purge_expired

    s = get_settings()
    counts = purge_expired(make_engine(s.migration_database_url or s.database_url), message_days, queue_days)
    typer.echo(f"silinen: {counts}")


@app.command()
def forget(tenant_id: str, wa_id: str) -> None:
    """KVKK silme talebi: bir müşterinin bir işletmedeki tüm verisini siler."""
    from esnaf.adapters.postgres.db import make_engine
    from esnaf.adapters.postgres.maintenance import forget_customer

    n = forget_customer(make_engine(get_settings().database_url), tenant_id, wa_id)
    typer.echo(f"silinen müşteri kaydı: {n}")


@app.command()
def chat(
    memory: bool = typer.Option(False, "--memory", help="Postgres yerine bellek içi depo kullan"),
    phone: str = typer.Option("905551112233", help="Sahte müşteri numarası (wa_id)"),
    api_url: str | None = typer.Option(None, help="Verilirse mesajlar imzalı HTTP isteğiyle API'ye gönderilir"),
    wait_s: float = typer.Option(10.0, help="Cevap için en fazla bekleme (sn)"),
    verbose: bool = typer.Option(False, "-v", help="Logları göster"),
) -> None:
    """Demo dükkanla terminalden sohbet (çıkmak için boş satır ya da Ctrl-D)."""
    s = get_settings()
    configure_logging("INFO" if verbose else "WARNING")
    c = build_container(s, memory=memory)
    tenant_id = c.queue.resolve("whatsapp", DEMO_PHONE_NUMBER_ID)
    if tenant_id is None:
        raise typer.Exit(code=_fail("Demo kiracı yok. Önce `make seed` çalıştırın."))
    seen = max((m.id or 0 for m in c.queue.peek_outbox(tenant_id)), default=0)
    typer.echo("Usta Berber Moda ile sohbet (demo). Çıkmak için boş satır.\n")
    while True:
        try:
            line = input("siz> ").strip()
        except EOFError:
            break
        if not line:
            break
        payload = build_text_payload(DEMO_PHONE_NUMBER_ID, phone, line, f"wamid.cli.{uuid.uuid4().hex}")
        if api_url:
            import httpx

            body = json.dumps(payload).encode()
            sig = sign(body, s.whatsapp_app_secret.get_secret_value())
            httpx.post(f"{api_url.rstrip('/')}/webhook/whatsapp", content=body,
                       headers={"X-Hub-Signature-256": sig, "Content-Type": "application/json"}).raise_for_status()
        else:
            for msg in parse_webhook(payload):
                c.queue.enqueue(tenant_id, msg)
        deadline = time.monotonic() + wait_s
        got_reply = False
        while time.monotonic() < deadline and not got_reply:
            if not api_url:
                c.worker.process_one()  # compose'taki işçi daha önce almış olabilir
            for m in c.queue.peek_outbox(tenant_id, seen):
                seen = max(seen, m.id or 0)
                if m.kind == "owner_alert":
                    typer.echo(f"  [işletme sahibine bildirim] {m.body}")
                elif m.recipient == phone:
                    typer.echo(f"bot> {m.body}")
                    got_reply = True
            if not got_reply:
                time.sleep(0.2)
        if not got_reply:
            typer.echo("(cevap gelmedi; işçi çalışıyor mu?)")


def _fail(msg: str) -> int:
    typer.echo(msg, err=True)
    return 1


if __name__ == "__main__":
    app()
