"""The database of the notes SaaS: one PostgreSQL database, every row tagged with its customer.

Two locks keep customers apart:
  1. every query of the app filters on customer_id (taken from the login, never from the request);
  2. row-level security in PostgreSQL: notes, users and api keys are only visible when
     app.customer_id (set per transaction by `scoped`) matches, FORCEd for the table owner too.
     A forgotten WHERE in the app still can't show another customer's rows.
"""
import contextlib
import os

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id          serial PRIMARY KEY,
    slug        text UNIQUE NOT NULL,
    name        text NOT NULL,
    created     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS users (
    id          serial PRIMARY KEY,
    customer_id int NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    email       text NOT NULL,
    pw_hash     text NOT NULL,
    created     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (customer_id, email)
);
CREATE TABLE IF NOT EXISTS api_keys (
    key_hash    text PRIMARY KEY,
    customer_id int NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    created     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS notes (
    id          serial PRIMARY KEY,
    customer_id int NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    author      text NOT NULL,
    title       text NOT NULL,
    body        text NOT NULL DEFAULT '',
    created     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notes_customer ON notes (customer_id, id DESC);
CREATE TABLE IF NOT EXISTS usage (
    customer_id int NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    day         date NOT NULL,
    requests    bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (customer_id, day)
);
"""

# tables a customer's session may only see its own rows of
TENANT_TABLES = ("users", "notes", "api_keys")

RLS = """
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['users', 'notes', 'api_keys'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    IF NOT EXISTS (SELECT 1 FROM pg_policies
                   WHERE schemaname = current_schema() AND tablename = t AND policyname = 'per_customer') THEN
      EXECUTE format($p$CREATE POLICY per_customer ON %I
        USING (customer_id = NULLIF(current_setting('app.customer_id', true), '')::int)
        WITH CHECK (customer_id = NULLIF(current_setting('app.customer_id', true), '')::int)$p$, t);
    END IF;
  END LOOP;
END $$;
"""

_pool = None


def pool():
    global _pool
    if _pool is None:
        url = os.environ.get("DATABASE_URL")
        if not url:
            raise RuntimeError("DATABASE_URL is not set")
        _pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("DB_POOL", "8")),
                               kwargs={"row_factory": dict_row}, open=True, timeout=10)
    return _pool


def migrate():
    """create the tables and the policies; several replicas may start at once (advisory lock)"""
    with pool().connection() as c:
        r = c.execute("SELECT rolsuper OR rolbypassrls AS bypass, current_user AS u FROM pg_roles "
                      "WHERE rolname = current_user").fetchone()
        if r["bypass"] and os.environ.get("ALLOW_RLS_BYPASS") != "1":
            raise RuntimeError(f"database role {r['u']} bypasses row-level security (superuser or BYPASSRLS): "
                               "customers would not be kept apart. Use an ordinary role (the PaaS database owner).")
        with c.transaction():
            c.execute("SELECT pg_advisory_xact_lock(4242)")
            c.execute(SCHEMA)
            c.execute(RLS)


@contextlib.contextmanager
def scoped(customer_id):
    """a transaction that sees only this customer's rows (row-level security)"""
    with pool().connection() as c:
        with c.transaction():
            c.execute("SELECT set_config('app.customer_id', %s, true)", (str(int(customer_id)),))
            yield c


@contextlib.contextmanager
def unscoped():
    """customers, usage and lookups by API key: no customer's rows of the tables above"""
    with pool().connection() as c:
        with c.transaction():
            c.execute("SELECT set_config('app.customer_id', '', true)")
            yield c


def ping():
    with pool().connection() as c:
        c.execute("SELECT 1")


def close():
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


__all__ = ["pool", "migrate", "scoped", "unscoped", "ping", "close", "psycopg"]
