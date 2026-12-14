from __future__ import annotations

import json

import pytest

from esnaf.adapters.llm_fake import FakeLLM
from esnaf.adapters.memory import MemoryQueue, MemoryStore
from esnaf.application.handoff import FALLBACK_REPLY
from esnaf.application.pipeline import AUDIO_NOT_UNDERSTOOD, MessagePipeline
from esnaf.application.prompting import reply_action, tool_action
from esnaf.domain.models import InboundKind, InboundMessage, Tenant
from esnaf.seed import DEMO_PHONE_NUMBER_ID


def msg(ext: str, text: str | None, kind: InboundKind = InboundKind.TEXT) -> InboundMessage:
    return InboundMessage(channel_address=DEMO_PHONE_NUMBER_ID, external_id=ext, sender="905551112233",
                          kind=kind, text=text, media_id="m" if kind == InboundKind.AUDIO else None)


class ScriptedLLM:
    """Sırayla verilen ham çıktıları döndürür."""

    def __init__(self, outputs: list[str]) -> None:
        self.outputs = list(outputs)
        self.prompts: list[str] = []

    def complete(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.outputs.pop(0)


@pytest.fixture
def pipe(store: MemoryStore, tenant: Tenant, clock):
    def make(llm=None, **kw):
        return MessagePipeline(store.uow, llm or FakeLLM(), clock=clock, **kw)
    return make


def outbox(store: MemoryStore, kind: str = "text") -> list[str]:
    return [r.message.body for _, r in store.outbox_rows() if r.message.kind == kind]


def test_price_question_uses_tool(pipe, store, tenant):
    r = pipe().handle(tenant.id, msg("1", "sac kesimi kac para"))
    assert r.tool_calls == ["get_price"] and r.reply == "Saç Kesimi ücretimiz 350,00 TL. Randevu ister misiniz?"
    assert outbox(store) == [r.reply]


def test_booking_flow_end_to_end(pipe, store, tenant):
    p = pipe()
    p.handle(tenant.id, msg("1", "yarın saç kesimi için yer var mı"))
    summary = p.handle(tenant.id, msg("2", "17:00 olsun adım Ahmet")).reply
    assert summary and "Onaylıyor musunuz" in summary
    done = p.handle(tenant.id, msg("3", "evet"))
    assert done.tool_calls == ["book_slot"] and "Randevunuz oluşturuldu" in (done.reply or "")
    (b,) = store.state.bookings.values()
    assert b.customer_name == "Ahmet"
    assert any("Yeni randevu" in a for a in outbox(store, "owner_alert"))


def test_duplicate_delivery_is_ignored(pipe, store, tenant):
    p = pipe()
    p.handle(tenant.id, msg("dup", "merhaba"))
    again = p.handle(tenant.id, msg("dup", "merhaba"))
    assert again.duplicate and len(outbox(store)) == 1


def test_hallucinated_price_regenerates_then_succeeds(pipe, store, tenant):
    llm = ScriptedLLM([
        tool_action("get_price", {"service_id": "sac_kesimi"}),
        reply_action("Saç kesimi 300 TL."),  # uydurma
        reply_action("Saç kesimi 350 TL."),
    ])
    r = pipe(llm).handle(tenant.id, msg("1", "saç kesimi ne kadar"))
    assert r.regenerated and r.reply == "Saç kesimi 350 TL." and not r.handed_off


def test_persistent_violation_hands_off(pipe, store, tenant):
    llm = ScriptedLLM([reply_action("Saç kesimi 300 TL."), reply_action("Yok, 280 TL.")])
    r = pipe(llm).handle(tenant.id, msg("1", "saç kesimi ne kadar"))
    assert r.reply == FALLBACK_REPLY and r.handed_off and r.tool_calls == ["handoff"]
    assert len(store.state.handoffs) == 1 and outbox(store) == [FALLBACK_REPLY]
    (conv_msgs,) = store.state.messages.values()
    assert [m.role for m in conv_msgs] == ["user", "assistant", "tool", "assistant"]


def test_invalid_json_twice_hands_off(pipe, tenant):
    r = pipe(ScriptedLLM(["bozuk", "yine bozuk"])).handle(tenant.id, msg("1", "selam"))
    assert r.reply == FALLBACK_REPLY and r.handed_off


def test_tool_step_limit(pipe, tenant):
    loop = [tool_action("get_price", {"service_id": "sac_kesimi"})] * 5
    r = pipe(ScriptedLLM(loop)).handle(tenant.id, msg("1", "fiyat"))
    assert r.tool_calls.count("get_price") == 4 and r.reply == FALLBACK_REPLY


def test_model_handoff_is_not_duplicated(pipe, store, tenant):
    r = pipe().handle(tenant.id, msg("1", "şikayetim var, yetkili ile görüşmek istiyorum"))
    assert r.handed_off and r.tool_calls == ["handoff"] and len(store.state.handoffs) == 1


def test_history_reaches_prompt(pipe, tenant):
    llm = ScriptedLLM([reply_action("Merhaba!"), reply_action("Tabii.")])
    p = pipe(llm)
    p.handle(tenant.id, msg("1", "merhaba"))
    p.handle(tenant.id, msg("2", "bir sorum var"))
    assert "merhaba" in llm.prompts[1] and llm.prompts[1].endswith("<|im_start|>assistant\n")
    assert json.loads(reply_action("Merhaba!"))["text"] in llm.prompts[1]


class FakeASR:
    def __init__(self, text: str | None) -> None:
        self.text = text

    def transcribe(self, audio: bytes, mime_type: str) -> str | None:
        return self.text


class FakeChannel:
    def download_media(self, media_id, channel_address=None):
        return b"ogg", "audio/ogg"

    def send(self, message):
        return "x"


def test_voice_note_goes_through_asr(pipe, tenant):
    r = pipe(asr=FakeASR("saç kesimi ne kadar"), channel=FakeChannel()).handle(
        tenant.id, msg("1", None, InboundKind.AUDIO))
    assert r.tool_calls == ["get_price"]


def test_voice_note_without_asr_gets_polite_reply(pipe, tenant):
    r = pipe().handle(tenant.id, msg("1", None, InboundKind.AUDIO))
    assert r.reply == AUDIO_NOT_UNDERSTOOD


def test_worker_and_outbox_dispatch(store, tenant, clock):
    from esnaf.adapters.console import ConsoleChannel
    from esnaf.application.worker import WorkerService

    q = MemoryQueue(store)
    ch = ConsoleChannel(printer=lambda *_: None)
    w = WorkerService(q, q, MessagePipeline(store.uow, FakeLLM(), clock=clock), ch)
    assert q.enqueue(tenant.id, msg("1", "adres neresi")) and not q.enqueue(tenant.id, msg("1", "adres neresi"))
    assert w.run_once() and not w.run_once()
    assert "Moda Cad." in ch.sent[0].body
