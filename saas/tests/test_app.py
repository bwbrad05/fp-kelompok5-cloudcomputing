"""Tests of the notes SaaS. The isolation tests need a PostgreSQL:

    docker run -d --name notes-test -e POSTGRES_PASSWORD=test -p 55432:5432 postgres:16-alpine
    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres pytest -q

Without TEST_DATABASE_URL only the tests that need no database run (the pipeline always sets it).
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import db  # noqa: E402

import app as notes  # noqa: E402

DB = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB, reason="TEST_DATABASE_URL not set")


def test_slugify():
    assert notes.slugify("Acme Corp") == "acme-corp"
    assert notes.slugify("  Café 42 ") == "caf-42"
    assert notes.slugify("42 team").startswith("t-")
    assert len(notes.slugify("x" * 100)) <= 31


def test_key_hash_is_stable_and_not_the_key():
    assert notes.key_hash("a.b") == notes.key_hash("a.b") != "a.b"


APP_ROLE, APP_PASS = "notes_app", "notes-app-pass"


@pytest.fixture()
def client():
    """the app runs as an ordinary role, as on the PaaS: a superuser would bypass row-level security"""
    if not DB:
        pytest.skip("TEST_DATABASE_URL not set")
    with db.psycopg.connect(DB, autocommit=True) as admin:          # TEST_DATABASE_URL: a superuser
        admin.execute("DROP SCHEMA IF EXISTS notes_test CASCADE")
        if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (APP_ROLE,)).fetchone():
            admin.execute(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_PASS}'")
        admin.execute(f"CREATE SCHEMA notes_test AUTHORIZATION {APP_ROLE}")
        admin.execute(f"ALTER ROLE {APP_ROLE} SET search_path = notes_test")
    url = db.psycopg.conninfo.make_conninfo(DB, user=APP_ROLE, password=APP_PASS)
    os.environ.update(DATABASE_URL=url, SECRET_KEY="test", USAGE_TOKEN="usage-test")
    db.close()
    application = notes.create_app()
    application.config["TESTING"] = True
    yield application
    db.close()


def signup(app, team, email="a@x.io"):
    c = app.test_client()
    r = c.post("/signup", data={"team": team, "email": email, "password": "password1"})
    assert r.status_code == 302, r.data
    key = None
    with c.session_transaction() as s:
        flashes = s.get("_flashes", [])
    for _, m in flashes:
        if "API key" in m:
            key = m.rsplit(" ", 1)[1]
    return c, key


@needs_db
def test_healthz(client):
    r = client.test_client().get("/healthz")
    assert r.status_code == 200 and r.json["ok"]


@needs_db
def test_two_customers_never_see_each_other(client):
    a, akey = signup(client, "Acme")
    b, bkey = signup(client, "Globex")
    a.post("/notes", data={"title": "acme secret plan"})
    b.post("/notes", data={"title": "globex roadmap"})

    pa, pb = a.get("/notes").data.decode(), b.get("/notes").data.decode()
    assert "acme secret plan" in pa and "globex roadmap" not in pa
    assert "globex roadmap" in pb and "acme secret plan" not in pb

    # Globex guesses Acme's note number: not found, through the page and through the API
    with db.unscoped() as c:
        acme_note = c.execute("SELECT id FROM notes", ()).fetchall()       # RLS: nothing without a customer
    assert acme_note == []
    with db.unscoped() as c:
        acme_id = c.execute("SELECT id FROM customers WHERE slug='acme'").fetchone()["id"]
    with db.scoped(acme_id) as c:
        nid = c.execute("SELECT id FROM notes").fetchone()["id"]
    assert b.get(f"/notes/{nid}").status_code == 404
    api = client.test_client()
    assert api.get(f"/api/notes/{nid}", headers={"X-API-Key": bkey}).status_code == 404
    assert api.get(f"/api/notes/{nid}", headers={"X-API-Key": akey}).status_code == 200
    titles = [n["title"] for n in api.get("/api/notes", headers={"X-API-Key": bkey}).json["notes"]]
    assert titles == ["globex roadmap"]


@needs_db
def test_row_level_security_without_where(client):
    """even a query that forgets the customer filter sees only its own customer's rows"""
    a, _ = signup(client, "Acme")
    b, _ = signup(client, "Globex")
    a.post("/notes", data={"title": "a1"})
    b.post("/notes", data={"title": "b1"})
    with db.unscoped() as c:
        ids = {r["slug"]: r["id"] for r in c.execute("SELECT id, slug FROM customers").fetchall()}
    with db.scoped(ids["acme"]) as c:
        assert [r["title"] for r in c.execute("SELECT title FROM notes").fetchall()] == ["a1"]
        with pytest.raises(db.psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO notes (customer_id, author, title) VALUES (%s, 'x', 'sneaky')", (ids["globex"],))


@needs_db
def test_refuses_a_role_that_bypasses_rls(client):
    os.environ["DATABASE_URL"] = DB                                 # the superuser
    db.close()
    with pytest.raises(RuntimeError, match="bypasses row-level security"):
        db.migrate()


@needs_db
def test_wrong_api_key_and_login(client):
    signup(client, "Acme")
    c = client.test_client()
    assert c.get("/api/notes", headers={"X-API-Key": "acme.wrong"}).status_code == 401
    r = c.post("/login", data={"team": "acme", "email": "a@x.io", "password": "nope-nope"})
    assert r.status_code == 401
    r = c.post("/login", data={"team": "acme", "email": "a@x.io", "password": "password1"})
    assert r.status_code == 302


@needs_db
def test_usage_per_customer(client):
    a, akey = signup(client, "Acme")
    b, _ = signup(client, "Globex")
    for _ in range(3):
        a.get("/notes")
    b.get("/notes")
    c = client.test_client()
    assert c.get("/api/usage").status_code == 401
    rows = {r["customer"]: r["requests"] for r in c.get("/api/usage", headers={"Authorization": "Bearer usage-test"}).json}
    assert rows["acme"] == 3 and rows["globex"] == 1
