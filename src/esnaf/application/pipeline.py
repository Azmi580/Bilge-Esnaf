"""Gelen mesaj işleme hattı (use case).

Akış: tekilleştir -> (ses -> ASR) -> normalleştir -> kart + geçmiş -> prompt ->
LLM tek eylem -> araç ise çalıştır ve döngü (en çok 4 adım) -> cevap ise
doğrula; ihlalde bir kez yeniden üret, yine ihlalde devret + güvenli cevap ->
turları kaydet -> giden mesajı outbox'a yaz. Hepsi tek kiracı işleminde.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from esnaf.application.handoff import FALLBACK_REPLY, create_handoff
from esnaf.application.prompting import (
    ActionError,
    build_system_prompt,
    parse_action,
    render_prompt,
    reply_action,
    tool_action,
)
from esnaf.domain.models import InboundKind, InboundMessage, Message, OutboundMessage
from esnaf.guardrails.normalize import normalize_incoming
from esnaf.guardrails.pii import mask_pii
from esnaf.guardrails.validator import Violation, build_context, validate_reply
from esnaf.ports.asr import ASR
from esnaf.ports.channel import Channel
from esnaf.ports.clock import Clock, SystemClock
from esnaf.ports.llm import LLM
from esnaf.ports.repository import UnitOfWorkFactory
from esnaf.tools.executor import ToolExecutor

log = logging.getLogger(__name__)

AUDIO_NOT_UNDERSTOOD = "Sesli mesajınızı anlayamadım, yazılı olarak iletebilir misiniz?"
UNSUPPORTED_REPLY = "Şu an yazılı ve sesli mesajlara cevap verebiliyorum. Yazarak iletebilir misiniz?"


@dataclass
class PipelineConfig:
    history_limit: int = 20  # prompta giren son mesaj sayısı
    max_tool_steps: int = 4
    fallback_reply: str = FALLBACK_REPLY


@dataclass
class HandleResult:
    reply: str | None
    duplicate: bool = False
    tool_calls: list[str] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    regenerated: bool = False
    handed_off: bool = False


class MessagePipeline:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        llm: LLM,
        asr: ASR | None = None,
        channel: Channel | None = None,
        clock: Clock | None = None,
        config: PipelineConfig | None = None,
    ) -> None:
        self.uow_factory = uow_factory
        self.llm = llm
        self.asr = asr
        self.channel = channel
        self.clock = clock or SystemClock()
        self.config = config or PipelineConfig()

    # --- giriş ---------------------------------------------------------------

    def _incoming_text(self, msg: InboundMessage) -> str | None:
        """Metni döndürür; ses ise ASR'den geçirir. Anlaşılamazsa None."""
        if msg.kind == InboundKind.TEXT:
            return msg.text or ""
        if msg.kind == InboundKind.AUDIO and msg.media_id and self.asr and self.channel:
            try:
                audio, mime = self.channel.download_media(msg.media_id, msg.channel_address)
                return self.asr.transcribe(audio, mime)
            except Exception:  # ASR hatası sohbeti düşürmemeli
                log.exception("sesli mesaj çözülemedi (msg=%s)", msg.external_id)
        return None

    def handle(self, tenant_id: str, msg: InboundMessage) -> HandleResult:
        # Ses tanıma veritabanı işleminin DIŞINDA yapılır (uzun sürebilir).
        raw_text = self._incoming_text(msg)
        log.info("gelen mesaj tenant=%s kind=%s text=%r", tenant_id, msg.kind, mask_pii(raw_text or ""))

        with self.uow_factory(tenant_id) as uow:
            if uow.conversations.has_inbound(msg.external_id):
                log.info("tekrar teslim, atlandı: %s", msg.external_id)
                return HandleResult(reply=None, duplicate=True)

            tenant = uow.tenants.get()
            customer = uow.customers.get_or_create(msg.sender, msg.sender_name)
            conversation = uow.conversations.get_or_create(customer.id)  # type: ignore[arg-type]
            assert conversation.id is not None
            now = self.clock.now()
            today = now.astimezone(ZoneInfo(tenant.timezone)).date()

            if raw_text is None or not raw_text.strip():
                placeholder = "[sesli mesaj]" if msg.kind == InboundKind.AUDIO else f"[{msg.kind.value}]"
                static = AUDIO_NOT_UNDERSTOOD if msg.kind == InboundKind.AUDIO else UNSUPPORTED_REPLY
                turns = [Message(role="user", content=placeholder, external_id=msg.external_id),
                         Message(role="assistant", content=reply_action(static))]
                uow.conversations.append(conversation.id, turns)
                uow.outbox.enqueue(OutboundMessage(tenant_id=tenant.id, channel_address=msg.channel_address,
                                                   recipient=msg.sender, body=static))
                return HandleResult(reply=static)

            text = normalize_incoming(raw_text)
            history = _trim_history(uow.conversations.recent_messages(conversation.id, self.config.history_limit))
            new_turns: list[Message] = [Message(role="user", content=text, external_id=msg.external_id)]
            system = {"role": "system", "content": build_system_prompt(tenant.card, today)}

            executor = ToolExecutor(uow, tenant, customer, conversation, now, channel_address=msg.channel_address)
            executor.last_user_text = text
            result = HandleResult(reply=None)

            def prompt_messages() -> list[dict[str, str]]:
                return [system, *(m.as_prompt() for m in history), *(m.as_prompt() for m in new_turns)]

            reply = self._run_turn(prompt_messages, new_turns, executor, today, result)
            if reply is None:
                # Güvenli geri dönüş: devret ve sabit cevap ver.
                reason = "Asistan güvenli cevap üretemedi"
                if result.violations:
                    reason += f" (doğrulama: {', '.join(result.violations[:5])})"
                if not executor.handed_off:
                    args = {"reason": reason, "urgency": "normal"}
                    new_turns.append(Message(role="assistant", content=tool_action("handoff", args)))
                    h = create_handoff(uow, tenant, customer, conversation, reason, "normal", msg.channel_address)
                    out = {"status": "handed_off", "handoff_id": h.id, "urgency": "normal"}
                    new_turns.append(Message(role="tool", content=json.dumps(out, ensure_ascii=False)))
                    result.tool_calls.append("handoff")
                reply = self.config.fallback_reply
                new_turns.append(Message(role="assistant", content=reply_action(reply)))
                result.handed_off = True

            result.handed_off = result.handed_off or executor.handed_off
            result.reply = reply
            uow.conversations.append(conversation.id, new_turns)
            uow.outbox.enqueue(OutboundMessage(tenant_id=tenant.id, channel_address=msg.channel_address,
                                               recipient=msg.sender, body=reply))
            log.info("cevap tenant=%s tools=%s text=%r", tenant_id, result.tool_calls, mask_pii(reply))
            return result

    # --- model döngüsü -------------------------------------------------------

    def _run_turn(self, prompt_messages, new_turns: list[Message], executor: ToolExecutor,
                  today: dt.date, result: HandleResult) -> str | None:
        """Cevap metnini döndürür; güvenli cevap üretilemezse None."""
        tool_steps = 0
        retried = False
        while True:
            messages = prompt_messages()
            raw = self.llm.complete(render_prompt(messages))
            try:
                action = parse_action(raw)
            except ActionError as e:
                log.warning("geçersiz eylem: %s", e)
                if retried:
                    return None
                retried = result.regenerated = True
                continue

            if action["type"] == "tool_call":
                if tool_steps >= self.config.max_tool_steps:
                    log.warning("araç adım sınırı aşıldı")
                    return None
                tool_steps += 1
                name, args = action["name"], action["arguments"]
                out = executor.execute(name, args)
                result.tool_calls.append(name)
                new_turns.append(Message(role="assistant", content=tool_action(name, args)))
                new_turns.append(Message(role="tool", content=json.dumps(out, ensure_ascii=False)))
                continue

            text = action["text"]
            violations: list[Violation] = validate_reply(text, build_context(messages, today))
            if not violations:
                new_turns.append(Message(role="assistant", content=reply_action(text)))
                return text
            result.violations = [str(v) for v in violations]
            log.warning("doğrulama ihlali: %s", result.violations)
            if retried:
                return None
            retried = result.regenerated = True


def _trim_history(history: list[Message]) -> list[Message]:
    """Geçmiş bir user mesajıyla başlamalı (kesilen araç turları modeli şaşırtır)."""
    for i, m in enumerate(history):
        if m.role == "user":
            return history[i:]
    return []
