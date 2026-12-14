"""İlk şema: kiracı tabloları, kuyruk/outbox, uygulama rolü ve RLS.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-14
"""

from __future__ import annotations

import os

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

APP_ROLE = "esnaf_app"

# RLS uygulanan (kiracıya ait) tablolar. tenants tablosunda anahtar "id".
TENANT_TABLES = ["services", "customers", "conversations", "messages", "bookings", "handoffs"]
# Altyapı tabloları: kiracılar arası işçi (worker) okur; RLS yok, sadece gerekli yetkiler.
INFRA_TABLES = ["channel_routes", "inbound_queue", "outbox"]

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE FUNCTION app_current_tenant() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;

CREATE TABLE tenants (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug          text NOT NULL UNIQUE,
    name          text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('berber', 'kuafor')),
    profile       jsonb NOT NULL,              -- adres, saatler, ödeme, kurallar, kampanya...
    timezone      text NOT NULL DEFAULT 'Europe/Istanbul',
    owner_wa_id   text,
    iban          text,
    iban_holder   text,
    iban_verified boolean NOT NULL DEFAULT false,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE services (
    tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    id           text NOT NULL CHECK (id ~ '^[a-z0-9_]+$'),
    name         text NOT NULL,
    duration_min int  NOT NULL CHECK (duration_min > 0 AND duration_min <= 600),
    price_try    numeric(10, 2) NOT NULL CHECK (price_try >= 0),
    sort_order   int  NOT NULL DEFAULT 0,
    active       boolean NOT NULL DEFAULT true,
    PRIMARY KEY (tenant_id, id)
);

CREATE TABLE channel_routes (
    channel   text NOT NULL,
    address   text NOT NULL,                   -- WhatsApp phone_number_id
    tenant_id uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    PRIMARY KEY (channel, address)
);

CREATE TABLE customers (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    wa_id        text NOT NULL,
    name         text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, wa_id)
);

CREATE TABLE conversations (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id   uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id bigint NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'handoff')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, customer_id)
);

CREATE TABLE messages (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            text NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content         text NOT NULL,
    external_id     text,                      -- WhatsApp mesaj kimliği (idempotency)
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX messages_external_uq ON messages (tenant_id, external_id) WHERE external_id IS NOT NULL;
CREATE INDEX messages_conversation_idx ON messages (conversation_id, id);
CREATE INDEX messages_created_idx ON messages (created_at);   -- saklama süresi temizliği

CREATE TABLE bookings (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id     uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    customer_id   bigint NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    service_id    text NOT NULL,
    customer_name text NOT NULL,
    starts_at     timestamptz NOT NULL,
    ends_at       timestamptz NOT NULL,
    price_try     numeric(10, 2) NOT NULL,
    status        text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('confirmed', 'cancelled')),
    created_at    timestamptz NOT NULL DEFAULT now(),
    CHECK (ends_at > starts_at),
    FOREIGN KEY (tenant_id, service_id) REFERENCES services(tenant_id, id),
    -- Tek koltuk varsayımı: aynı kiracıda onaylı randevular zaman olarak çakışamaz.
    CONSTRAINT bookings_no_overlap EXCLUDE USING gist (
        tenant_id WITH =, tstzrange(starts_at, ends_at) WITH &&
    ) WHERE (status = 'confirmed')
);

CREATE TABLE handoffs (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    conversation_id bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    reason          text NOT NULL,
    urgency         text NOT NULL CHECK (urgency IN ('normal', 'high')),
    status          text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    resolved_at     timestamptz
);

CREATE TABLE inbound_queue (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id    uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    channel      text NOT NULL,
    external_id  text NOT NULL,
    ordering_key text NOT NULL,                -- aynı müşterinin mesajları sırayla işlenir
    payload      jsonb NOT NULL,
    status       text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'processing', 'done', 'failed')),
    attempts     int  NOT NULL DEFAULT 0,
    visible_at   timestamptz NOT NULL DEFAULT now(),
    last_error   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (channel, external_id)
);
CREATE INDEX inbound_queue_ready_idx ON inbound_queue (visible_at, id) WHERE status IN ('queued', 'processing');
CREATE INDEX inbound_queue_order_idx ON inbound_queue (tenant_id, ordering_key, id)
    WHERE status IN ('queued', 'processing');

CREATE TABLE outbox (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id       uuid NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    channel         text NOT NULL DEFAULT 'whatsapp',
    channel_address text,
    recipient       text NOT NULL,
    kind            text NOT NULL DEFAULT 'text' CHECK (kind IN ('text', 'owner_alert')),
    body            text NOT NULL,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sending', 'sent', 'failed')),
    attempts        int  NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    provider_id     text,
    last_error      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    sent_at         timestamptz
);
CREATE INDEX outbox_ready_idx ON outbox (next_attempt_at, id) WHERE status IN ('pending', 'sending');
"""


def _quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    op.execute(SCHEMA)

    # Uygulama rolü: süper kullanıcı değil, BYPASSRLS yok -> RLS'e tabi.
    op.execute(f"""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOBYPASSRLS;
            END IF;
        END $$;
    """)
    password = os.environ.get("ESNAF_APP_DB_PASSWORD")
    if password:
        op.execute(f"ALTER ROLE {APP_ROLE} LOGIN PASSWORD {_quote_literal(password)}")

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT EXECUTE ON FUNCTION app_current_tenant() TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON tenants TO {APP_ROLE}")
    for t in TENANT_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {APP_ROLE}")
    for t in INFRA_TABLES:
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {t} TO {APP_ROLE}")

    # RLS: FORCE ile tablo sahibi de politikaya tabi olur (süper kullanıcılar hariç).
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY tenant_isolation ON tenants "
               "USING (id = app_current_tenant()) WITH CHECK (id = app_current_tenant())")
    for t in TENANT_TABLES:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {t} "
                   "USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())")


def downgrade() -> None:
    for t in reversed(["tenants", *TENANT_TABLES, *INFRA_TABLES]):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS app_current_tenant()")
    # Rol küme genelidir; başka veritabanları kullanıyor olabilir, bilerek silinmez.
