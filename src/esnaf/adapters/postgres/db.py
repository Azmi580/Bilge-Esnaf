"""Postgres bağlantısı ve kiracı iş birimi (RLS için SET LOCAL app.tenant_id)."""

from __future__ import annotations

import uuid
from contextlib import AbstractContextManager
from types import TracebackType
from typing import Self

from sqlalchemy import Connection, Engine, create_engine, text

from esnaf.adapters.postgres.repositories import (
    PgBookings,
    PgConversations,
    PgCustomers,
    PgHandoffs,
    PgOutboxWriter,
    PgTenants,
)


def make_engine(url: str, **kwargs) -> Engine:
    return create_engine(url, pool_pre_ping=True, **kwargs)


class PgUnitOfWork:
    """Tek kiracı, tek işlem. Çıkışta istisna yoksa commit, varsa rollback."""

    def __init__(self, engine: Engine, tenant_id: str) -> None:
        self.engine = engine
        self.tenant_id = str(uuid.UUID(tenant_id))  # geçersiz kimliği erken reddet
        self._tx: AbstractContextManager[Connection] | None = None

    def __enter__(self) -> Self:
        tx = self.engine.begin()
        conn = tx.__enter__()
        self._tx = tx
        # is_local=true -> SET LOCAL: işlem bitince sıfırlanır, havuzdaki bağlantıya sızmaz.
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": self.tenant_id})
        self.conn = conn
        self.tenants = PgTenants(conn, self.tenant_id)
        self.customers = PgCustomers(conn, self.tenant_id)
        self.conversations = PgConversations(conn, self.tenant_id)
        self.bookings = PgBookings(conn, self.tenant_id)
        self.handoffs = PgHandoffs(conn, self.tenant_id)
        self.outbox = PgOutboxWriter(conn, self.tenant_id)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        assert self._tx is not None
        self._tx.__exit__(exc_type, exc, tb)
        self._tx = None


def uow_factory(engine: Engine):
    def make(tenant_id: str) -> PgUnitOfWork:
        return PgUnitOfWork(engine, tenant_id)

    return make
