"""Bileşim kökü (composition root): ayarlara göre adaptörleri seçip birbirine bağlar."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from esnaf.adapters.asr import FasterWhisperASR, NullASR
from esnaf.adapters.console import LoggingChannel
from esnaf.adapters.llm_fake import FakeLLM
from esnaf.adapters.llm_openai import OpenAICompatibleLLM
from esnaf.application.pipeline import MessagePipeline, PipelineConfig
from esnaf.application.worker import WorkerService
from esnaf.config import Settings
from esnaf.ports.asr import ASR
from esnaf.ports.channel import Channel
from esnaf.ports.clock import Clock
from esnaf.ports.llm import LLM


@dataclass
class Container:
    settings: Settings
    queue: Any  # TenantRouter + InboundQueue + OutboxStore (+ peek_outbox)
    pipeline: MessagePipeline
    worker: WorkerService
    channel: Channel
    engine: Any = None  # Postgres modunda SQLAlchemy Engine
    store: Any = None  # bellek modunda MemoryStore


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def build_llm(s: Settings) -> LLM:
    if s.llm_backend == "openai":
        return OpenAICompatibleLLM(
            base_url=s.llm_base_url, model=s.llm_model,
            api_key=s.llm_api_key.get_secret_value() if s.llm_api_key else None,
            max_tokens=s.llm_max_tokens, temperature=s.llm_temperature, timeout_s=s.llm_timeout_s,
            guided_mode=s.llm_guided_mode,
        )
    return FakeLLM()


def build_asr(s: Settings) -> ASR:
    if s.asr_backend == "faster_whisper":
        return FasterWhisperASR(model_size=s.asr_model_size)
    return NullASR()


def build_channel(s: Settings) -> Channel:
    if s.whatsapp_send and s.whatsapp_access_token:
        from esnaf.adapters.whatsapp.client import WhatsAppCloudClient

        return WhatsAppCloudClient(s.whatsapp_access_token.get_secret_value(), api_version=s.whatsapp_api_version)
    return LoggingChannel()


def build_container(s: Settings, *, memory: bool = False, channel: Channel | None = None,
                    llm: LLM | None = None, clock: Clock | None = None) -> Container:
    channel = channel or build_channel(s)
    config = PipelineConfig(history_limit=s.history_limit, max_tool_steps=s.max_tool_steps)
    if memory:
        from esnaf.adapters.memory import MemoryQueue, MemoryStore
        from esnaf.seed import seed_memory

        store = MemoryStore()
        seed_memory(store)
        queue: Any = MemoryQueue(store)
        uow_factory = store.uow
        engine = None
    else:
        from esnaf.adapters.postgres.db import make_engine
        from esnaf.adapters.postgres.db import uow_factory as pg_uow_factory
        from esnaf.adapters.postgres.queue import PgQueue

        engine = make_engine(s.database_url)
        queue = PgQueue(engine, max_outbox_attempts=s.max_job_attempts)
        uow_factory = pg_uow_factory(engine)
        store = None
    pipeline = MessagePipeline(uow_factory, llm or build_llm(s), asr=build_asr(s), channel=channel, clock=clock,
                               config=config)
    worker = WorkerService(queue, queue, pipeline, channel, max_attempts=s.max_job_attempts)
    return Container(settings=s, queue=queue, pipeline=pipeline, worker=worker, channel=channel, engine=engine,
                     store=store)
