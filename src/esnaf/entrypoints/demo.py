"""Colab demosu için yardımcılar: WhatsApp olmadan metinle sohbet + vLLM sunucusunu başlatma.

Mesajlar CLI'daki gibi sahte WhatsApp webhook gövdesine çevrilir ve gerçek hattan
(normalleştirme -> model -> araçlar -> doğrulayıcı) geçer. Depo bellek içidir:
Colab kapanınca randevular da silinir.

    sohbet = DemoChat(OpenAICompatibleLLM("http://127.0.0.1:8000/v1", "esnaf",
                                          guided_mode="structured_outputs"))
    print(sohbet.yaz("yarın 5te saç kesimi için yer var mı"))
"""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from esnaf.adapters.llm_openai import OpenAICompatibleLLM
from esnaf.adapters.whatsapp.webhook import build_text_payload, parse_webhook
from esnaf.application.prompting import ActionError, parse_action, render_prompt
from esnaf.config import Settings
from esnaf.domain.models import Message
from esnaf.entrypoints.bootstrap import build_container
from esnaf.ports.llm import LLM
from esnaf.seed import DEMO_PHONE_NUMBER_ID


class RecordingLLM:
    """Modelin ham çıktılarını saklar (ekranda geçersiz çıktıyı göstermek için)."""

    def __init__(self, inner: LLM) -> None:
        self.inner = inner
        self.outputs: list[str] = []

    def complete(self, prompt: str) -> str:
        raw = self.inner.complete(prompt)
        self.outputs.append(raw)
        return raw


@dataclass
class Turn:
    reply: str | None
    trace: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return "\n".join([f"bot> {self.reply}", *self.trace])


TZ = ZoneInfo("Europe/Istanbul")


def _when(d) -> str:
    return f"{d.astimezone(TZ):%d.%m.%Y %H:%M}"


def _short(obj: object, limit: int = 300) -> str:
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return s if len(s) <= limit else s[:limit] + "…"


class DemoChat:
    """Demo dükkanla (Usta Berber Moda) bellek içi sohbet."""

    def __init__(self, llm: LLM, phone: str = "905551112233", settings: Settings | None = None) -> None:
        self.llm = RecordingLLM(llm)
        self.c = build_container(settings or Settings(), memory=True, llm=self.llm)
        self.store = self.c.store
        tenant_id = self.c.queue.resolve("whatsapp", DEMO_PHONE_NUMBER_ID)
        assert tenant_id is not None
        self.tenant_id: str = tenant_id
        self.phone = phone
        self._seen_outbox = 0
        self._seen_bookings: set[int] = set()
        self._seen_handoffs: set[int] = set()

    def yeni_musteri(self) -> str:
        """Yeni bir müşteri numarasıyla temiz sohbet başlatır (eski randevular durur)."""
        self.phone = "90555" + uuid.uuid4().hex[:7].translate(str.maketrans("abcdef", "123456"))
        return self.phone

    def yaz(self, text: str, ayrinti: bool = True) -> Turn:
        """Müşteri mesajını işler, cevabı (ve istenirse araç adımlarını) döndürür."""
        before = {cid: len(msgs) for cid, msgs in self.store.state.messages.items()}
        self.llm.outputs.clear()
        payload = build_text_payload(DEMO_PHONE_NUMBER_ID, self.phone, text, f"wamid.demo.{uuid.uuid4().hex}")
        result = None
        for msg in parse_webhook(payload):
            result = self.c.pipeline.handle(self.tenant_id, msg)
        assert result is not None
        turn = Turn(reply=result.reply)
        if not ayrinti:
            return turn
        for cid, msgs in self.store.state.messages.items():
            turn.trace += [_describe(m) for m in msgs[before.get(cid, 0):] if m.role in ("assistant", "tool")][:-1]
        for raw in self.llm.outputs:
            try:
                parse_action(raw)
            except ActionError as e:
                turn.trace.append(f"  [geçersiz model çıktısı: {e}] {_short(raw, 200)}")
        if result.violations:
            turn.trace.append(f"  [doğrulayıcı reddetti] {'; '.join(result.violations)}")
        if result.regenerated:
            turn.trace.append("  [model cevabı bir kez yeniden üretti]")
        turn.trace += self._new_records()
        return turn

    def _new_records(self) -> list[str]:
        out = []
        s = self.store.state
        for bid, b in sorted(s.bookings.items()):
            if bid not in self._seen_bookings:
                self._seen_bookings.add(bid)
                out.append(f"  [RANDEVU OLUŞTU #{bid}] {b.service_id} {_when(b.starts_at)} - {b.customer_name}")
        for hid, h in sorted(s.handoffs.items()):
            if hid not in self._seen_handoffs:
                self._seen_handoffs.add(hid)
                out.append(f"  [İŞLETME SAHİBİNE DEVREDİLDİ #{hid}] aciliyet={h.urgency}: {h.reason}")
        for oid, row in self.store.outbox_rows():
            if oid > self._seen_outbox:
                self._seen_outbox = oid
                if row.message.kind == "owner_alert":
                    out.append(f"  [işletme sahibine bildirim] {_short(row.message.body, 200)}")
        return out

    def randevular(self) -> list[str]:
        return [f"#{i} {b.service_id} {_when(b.starts_at)} - {b.customer_name}"
                f" ({'iptal' if b.status == 'cancelled' else 'onaylı'})"
                for i, b in sorted(self.store.state.bookings.items())]


def _describe(m: Message) -> str:
    if m.role == "tool":
        return f"  [araç sonucu] {_short(m.content)}"
    try:
        a = json.loads(m.content)
    except json.JSONDecodeError:
        return f"  [model] {_short(m.content)}"
    if a.get("type") == "tool_call":
        return f"  [araç çağrısı] {a.get('name')} {_short(a.get('arguments', {}))}"
    return f"  [ara cevap] {_short(a.get('text', ''))}"


def sohbet_dongusu(chat: DemoChat, ayrinti: bool = True) -> None:
    """input() ile sohbet. Boş satır: çık. 'yeni': yeni müşteri. 'randevular': listeyi göster."""
    print("Müşteri gibi yazın. Boş satır = çıkış, 'yeni' = yeni müşteri, 'randevular' = liste.\n", flush=True)
    while True:
        try:
            line = input("siz> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            break
        if line.lower() == "yeni":
            print(f"(yeni müşteri: {chat.yeni_musteri()})", flush=True)
            continue
        if line.lower() == "randevular":
            print("\n".join(chat.randevular()) or "(henüz randevu yok)", flush=True)
            continue
        t0 = time.monotonic()
        try:
            turn = chat.yaz(line, ayrinti=ayrinti)
        except Exception as e:  # sunucu düştüyse döngü kırılmasın, sebebi görünsün
            print(f"(HATA: {type(e).__name__}: {e})", flush=True)
            continue
        print(f"{turn}\n  ({time.monotonic() - t0:.1f} sn)\n", flush=True)
    print("Sohbet bitti.", flush=True)


# --- vLLM sunucusu ---------------------------------------------------------------


def tail(path: str | Path, n: int = 40) -> str:
    p = Path(path)
    if not p.exists():
        return "(log dosyası yok)"
    return "\n".join(p.read_text(errors="replace").splitlines()[-n:])


def start_server(cmd: Sequence[str], log_path: str | Path, base_url: str, timeout_s: float = 1200,
                 poll_s: float = 10) -> subprocess.Popen:
    """Sunucuyu arka planda başlatır, hazır olana kadar ilerleme yazar.

    Süreç ölürse ya da süre dolarsa logun sonunu gösterip RuntimeError fırlatır.
    """
    log = open(log_path, "w")  # noqa: SIM115 - süreç yaşadıkça açık kalmalı
    proc = subprocess.Popen(list(cmd), stdout=log, stderr=subprocess.STDOUT)
    t0 = time.monotonic()
    print(f"Sunucu başlatıldı (pid {proc.pid}). Log: {log_path}", flush=True)
    while True:
        elapsed = time.monotonic() - t0
        if proc.poll() is not None:
            raise RuntimeError(f"Sunucu {elapsed:.0f}. saniyede kapandı (çıkış kodu {proc.returncode}).\n"
                               f"--- log sonu ---\n{tail(log_path)}")
        try:
            r = httpx.get(f"{base_url.rstrip('/')}/models", timeout=5)
            if r.status_code == 200:
                print(f"HAZIR: {elapsed:.0f} sn. Modeller: {[m['id'] for m in r.json()['data']]}", flush=True)
                return proc
        except httpx.HTTPError:
            pass
        if elapsed > timeout_s:
            proc.terminate()
            raise RuntimeError(f"Sunucu {timeout_s:.0f} sn içinde hazır olmadı, durduruldu.\n"
                               f"--- log sonu ---\n{tail(log_path)}")
        last = tail(log_path, 1).strip()
        print(f"  {elapsed:4.0f} sn | {last[:160]}", flush=True)
        time.sleep(poll_s)


PROBE_MESSAGES = [{"role": "user", "content": "Merhaba, bana uzun bir şiir yazar mısın?"}]


def pick_guided_mode(base_url: str, model: str, modes: Sequence[str] = ("structured_outputs", "guided_json")
                     ) -> str | None:
    """Sunucunun gerçekten JSON'a zorladığı parametre adını bulur.

    Sistem mesajı olmayan, düz metin isteyen bir prompt gönderir: zorlama çalışmıyorsa
    model düz yazı üretir ve parse_action başarısız olur. Yeni vLLM eski alanı sessizce
    yok saydığı için sadece 200 dönmesine bakmak yetmez.
    """
    prompt = render_prompt(PROBE_MESSAGES)
    for mode in modes:
        llm = OpenAICompatibleLLM(base_url, model, guided_mode=mode, max_tokens=120, retries=0)  # type: ignore[arg-type]
        try:
            raw = llm.complete(prompt)
            parse_action(raw)
        except (httpx.HTTPError, ActionError) as e:
            print(f"  {mode}: olmadı ({type(e).__name__}: {_short(str(e), 150)})", flush=True)
            continue
        print(f"  {mode}: çalışıyor -> {_short(raw, 150)}", flush=True)
        return mode
    return None
