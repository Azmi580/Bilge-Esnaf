"""Gerçek Postgres fikstürü.

ESNAF_TEST_DATABASE_URL (süper kullanıcı) verilmişse onu kullanır (CI).
Verilmemişse ve Postgres 16 ikilileri varsa initdb/pg_ctl ile geçici bir küme
açar. İkisi de yoksa testler atlanır (skip).
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, make_url, text

PG_BIN = Path(os.environ.get("ESNAF_PG_BIN", "/usr/lib/postgresql/16/bin"))
APP_PASSWORD = "esnaf_app_test"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _run_as_pg(cmd: list[str]) -> None:
    # initdb root olarak çalışmaz; root isek postgres kullanıcısına geç.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        cmd = ["runuser", "-u", "postgres", "--", *cmd]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


@pytest.fixture(scope="session")
def pg_admin_url() -> Iterator[str]:
    url = os.environ.get("ESNAF_TEST_DATABASE_URL")
    if url:
        yield url
        return
    if not (PG_BIN / "initdb").exists():
        pytest.skip("Postgres yok: ESNAF_TEST_DATABASE_URL verin ya da Postgres 16 kurun")
    tmp = Path(tempfile.mkdtemp(prefix="esnaf-pg-"))
    data = tmp / "data"
    if os.geteuid() == 0:
        shutil.chown(tmp, user="postgres")
    port = _free_port()
    try:
        _run_as_pg([str(PG_BIN / "initdb"), "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8",
                    "--locale=C"])
        _run_as_pg([str(PG_BIN / "pg_ctl"), "-D", str(data), "-w", "-l", str(tmp / "pg.log"), "-o",
                    f"-p {port} -k {tmp} -c listen_addresses=127.0.0.1 -c fsync=off", "start"])
    except (subprocess.CalledProcessError, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        pytest.skip(f"geçici Postgres başlatılamadı: {e}")
    admin = create_engine(f"postgresql+psycopg://postgres@127.0.0.1:{port}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text("CREATE DATABASE esnaf_test"))
    admin.dispose()
    try:
        yield f"postgresql+psycopg://postgres@127.0.0.1:{port}/esnaf_test"
    finally:
        _run_as_pg([str(PG_BIN / "pg_ctl"), "-D", str(data), "-m", "immediate", "stop"])
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="session")
def migrated(pg_admin_url: str) -> Iterator[tuple[Engine, Engine]]:
    """(sahip motoru, uygulama motoru). Uygulama motoru esnaf_app rolüyle bağlanır (RLS'e tabi)."""
    from alembic import command
    from alembic.config import Config

    os.environ["ESNAF_APP_DB_PASSWORD"] = APP_PASSWORD
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", pg_admin_url.replace("%", "%%"))
    command.upgrade(cfg, "head")

    app_url = make_url(pg_admin_url).set(username="esnaf_app", password=APP_PASSWORD)
    owner = create_engine(pg_admin_url)
    app = create_engine(app_url)
    yield owner, app
    app.dispose()
    owner.dispose()


TABLES = ("bookings, handoffs, messages, conversations, customers, services, channel_routes, inbound_queue, "
          "outbox, tenants")


@pytest.fixture
def pg(migrated: tuple[Engine, Engine]) -> tuple[Engine, Engine]:
    owner, app = migrated
    with owner.begin() as c:
        c.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    return owner, app
