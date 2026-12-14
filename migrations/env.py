"""Alembic ortamı. Göçler tablo SAHİBİ rolle çalışır (RLS'i atlayabilen rol)."""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _url() -> str:
    url = (config.get_main_option("sqlalchemy.url") or os.environ.get("ESNAF_MIGRATION_DATABASE_URL")
           or os.environ.get("ESNAF_DATABASE_URL"))
    if not url:
        raise RuntimeError("ESNAF_MIGRATION_DATABASE_URL tanımlı değil")
    return url


def run_migrations_offline() -> None:
    context.configure(url=_url(), literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
