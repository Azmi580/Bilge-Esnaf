"""Ortak test fikstürleri: sabit saat, bellek içi depo, demo kiracı."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from esnaf.adapters.memory import MemoryQueue, MemoryStore
from esnaf.domain.models import Tenant
from esnaf.ports.clock import FixedClock
from esnaf.seed import seed_memory

IST = ZoneInfo("Europe/Istanbul")
# 14 Aralık 2026 Pazartesi, 10:00 (İstanbul)
NOW = dt.datetime(2026, 12, 14, 10, 0, tzinfo=IST)


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(NOW)


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def tenant(store: MemoryStore) -> Tenant:
    return seed_memory(store)


@pytest.fixture
def queue(store: MemoryStore, tenant: Tenant) -> MemoryQueue:
    return MemoryQueue(store)
