"""Notes: a multi-tenant SaaS on our PaaS.

A customer (a team) signs up and gets its own space: its users, its notes, its API key. Customers
never see each other's data (see db.py). Usage (requests per customer and day) is counted for
billing and read by the provider's meter at /api/usage.

Settings (environment, set with `paas env`):
    DATABASE_URL   from the PaaS (paas deploy ... --db saas)
    SECRET_KEY     signs the login cookie: the same on every replica
    USAGE_TOKEN    Bearer token for GET /api/usage (the meter)
    APP_VERSION    shown in the footer and /healthz (the pipeline sets the commit)
"""
import collections
import hashlib
import hmac
import os
import re
import secrets
import threading
import time

import db
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

SLUG = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")


def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not s or not s[0].isalpha():
        s = "t-" + s
    return s[:31].rstrip("-")


def key_hash(key):
    return hashlib.sha256(key.encode()).hexdigest()


class Usage:
    """requests per customer, counted in memory and added to the database every few seconds"""

    def __init__(self, every=10):
        self.counts, self.lock, self.every = collections.Counter(), threading.Lock(), every
        self.thread = None

    def hit(self, customer_id):
        with self.lock:
            self.counts[customer_id] += 1
        if self.thread is None:
            self.thread = threading.Thread(target=self.loop, daemon=True)
            self.thread.start()

    def flush(self):
        with self.lock:
            counts, self.counts = self.counts, collections.Counter()
        if not counts:
            return
        try:
            with db.unscoped() as c:
                for cid, n in counts.items():
                    c.execute("""INSERT INTO usage (customer_id, day, requests) VALUES (%s, CURRENT_DATE, %s)
                                 ON CONFLICT (customer_id, day) DO UPDATE SET requests = usage.requests + EXCLUDED.requests""",
                              (cid, n))
        except Exception:                       # the database is away: keep the counts for the next try
            with self.lock:
                self.counts.update(counts)

    def loop(self):
        while True:
            time.sleep(self.every)
            self.flush()


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    version = os.environ.get("APP_VERSION", "dev")
    usage = Usage()
    app.usage = usage
    if os.environ.get("DATABASE_URL") and os.environ.get("SKIP_MIGRATE") != "1":
        db.migrate()

    @app.context_processor
    def common():
        return {"version": version, "me": g.get("me"), "replica": os.environ.get("HOSTNAME", "")[:12]}

    # ---- who is calling
    @app.before_request
    def who():
        g.me = None
        if session.get("cid"):
            g.me = {"cid": session["cid"], "slug": session["slug"], "email": session["email"], "name": session["name"]}

    def need_login():
        if not g.me:
            abort(redirect(url_for("login")))
        usage.hit(g.me["cid"])
        return g.me

    def api_customer():
        key = request.headers.get("X-API-Key", "")
        slug, _, _ = key.partition(".")
        if not SLUG.match(slug):
            abort(401)
        with db.unscoped() as c:
            row = c.execute("SELECT id, slug FROM customers WHERE slug=%s", (slug,)).fetchone()
        if not row:
            abort(401)
        with db.scoped(row["id"]) as c:
            ok = c.execute("SELECT 1 FROM api_keys WHERE key_hash=%s", (key_hash(key),)).fetchone()
        if not ok:
            abort(401)
        usage.hit(row["id"])
        return row

    # ---- pages
    @app.get("/")
    def index():
        if g.me:
            return redirect(url_for("notes"))
        return render_template("index.html")

    @app.route("/signup", methods=["GET", "POST"])
    def signup():
        if request.method == "GET":
            return render_template("signup.html")
        name = request.form.get("team", "").strip()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        slug = slugify(name)
        if not name or len(name) > 80 or not EMAIL.match(email) or len(pw) < 8 or not SLUG.match(slug):
            flash("A team name, an e-mail address and a password of 8 characters or more, please.")
            return render_template("signup.html"), 422
        try:
            with db.unscoped() as c:
                cid = c.execute("INSERT INTO customers (slug, name) VALUES (%s, %s) RETURNING id", (slug, name)).fetchone()["id"]
        except db.psycopg.errors.UniqueViolation:
            flash(f"The team '{slug}' exists already: log in, or choose another name.")
            return render_template("signup.html"), 409
        key = f"{slug}.{secrets.token_urlsafe(24)}"
        with db.scoped(cid) as c:
            c.execute("INSERT INTO users (customer_id, email, pw_hash) VALUES (%s, %s, %s)",
                      (cid, email, generate_password_hash(pw)))
            c.execute("INSERT INTO api_keys (key_hash, customer_id) VALUES (%s, %s)", (key_hash(key), cid))
        session.clear()
        session.update(cid=cid, slug=slug, email=email, name=name)
        flash(f"Welcome, {name}. Your API key (shown once): {key}")
        return redirect(url_for("notes"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "GET":
            return render_template("login.html")
        slug = request.form.get("team", "").strip().lower()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        row = user = None
        if SLUG.match(slug):
            with db.unscoped() as c:
                row = c.execute("SELECT id, slug, name FROM customers WHERE slug=%s", (slug,)).fetchone()
        if row:
            with db.scoped(row["id"]) as c:
                user = c.execute("SELECT email, pw_hash FROM users WHERE email=%s", (email,)).fetchone()
        if not user or not check_password_hash(user["pw_hash"], pw):
            flash("Team, e-mail or password is wrong.")
            return render_template("login.html"), 401
        session.clear()
        session.update(cid=row["id"], slug=row["slug"], email=email, name=row["name"])
        return redirect(url_for("notes"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("index"))

    @app.get("/notes")
    def notes():
        me = need_login()
        with db.scoped(me["cid"]) as c:
            rows = c.execute("SELECT id, author, title, body, created FROM notes WHERE customer_id=%s "
                             "ORDER BY id DESC LIMIT 200", (me["cid"],)).fetchall()
            users = c.execute("SELECT email FROM users WHERE customer_id=%s ORDER BY email", (me["cid"],)).fetchall()
        return render_template("notes.html", notes=rows, users=users)

    @app.post("/notes")
    def add_note():
        me = need_login()
        title = request.form.get("title", "").strip()[:200]
        body = request.form.get("body", "").strip()[:10000]
        if title:
            with db.scoped(me["cid"]) as c:
                c.execute("INSERT INTO notes (customer_id, author, title, body) VALUES (%s, %s, %s, %s)",
                          (me["cid"], me["email"], title, body))
        return redirect(url_for("notes"))

    @app.get("/notes/<int:nid>")
    def note(nid):
        me = need_login()
        with db.scoped(me["cid"]) as c:
            row = c.execute("SELECT * FROM notes WHERE id=%s AND customer_id=%s", (nid, me["cid"])).fetchone()
        if not row:
            abort(404)
        return render_template("note.html", n=row)

    @app.post("/notes/<int:nid>/delete")
    def delete_note(nid):
        me = need_login()
        with db.scoped(me["cid"]) as c:
            c.execute("DELETE FROM notes WHERE id=%s AND customer_id=%s", (nid, me["cid"]))
        return redirect(url_for("notes"))

    @app.post("/members")
    def add_member():
        me = need_login()
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        if not EMAIL.match(email) or len(pw) < 8:
            flash("An e-mail address and a password of 8 characters or more, please.")
        else:
            try:
                with db.scoped(me["cid"]) as c:
                    c.execute("INSERT INTO users (customer_id, email, pw_hash) VALUES (%s, %s, %s)",
                              (me["cid"], email, generate_password_hash(pw)))
                flash(f"{email} can now log in to {me['slug']}.")
            except db.psycopg.errors.UniqueViolation:
                flash(f"{email} is a member already.")
        return redirect(url_for("notes"))

    # ---- JSON API (X-API-Key: <team>.<secret>)
    @app.get("/api/notes")
    def api_notes():
        cust = api_customer()
        with db.scoped(cust["id"]) as c:
            rows = c.execute("SELECT id, author, title, body, created FROM notes WHERE customer_id=%s "
                             "ORDER BY id DESC LIMIT 50", (cust["id"],)).fetchall()
        return jsonify(customer=cust["slug"], notes=[dict(r, created=r["created"].isoformat()) for r in rows])

    @app.post("/api/notes")
    def api_add_note():
        cust = api_customer()
        b = request.get_json(silent=True) or {}
        title = str(b.get("title", "")).strip()[:200]
        if not title:
            return jsonify(detail="title is needed"), 422
        with db.scoped(cust["id"]) as c:
            nid = c.execute("INSERT INTO notes (customer_id, author, title, body) VALUES (%s, 'api', %s, %s) RETURNING id",
                            (cust["id"], title, str(b.get("body", ""))[:10000])).fetchone()["id"]
        return jsonify(id=nid), 201

    @app.get("/api/notes/<int:nid>")
    def api_note(nid):
        cust = api_customer()
        with db.scoped(cust["id"]) as c:
            row = c.execute("SELECT id, author, title, body FROM notes WHERE id=%s AND customer_id=%s",
                            (nid, cust["id"])).fetchone()
        if not row:
            return jsonify(detail="not found"), 404
        return jsonify(row)

    # ---- for the platform and the provider
    @app.get("/healthz")
    def healthz():
        try:
            db.ping()
        except Exception as e:
            return jsonify(ok=False, version=version, error=type(e).__name__), 503
        return jsonify(ok=True, version=version)

    @app.get("/api/usage")
    def api_usage():
        tok = os.environ.get("USAGE_TOKEN", "")
        auth = request.headers.get("Authorization", "")
        if not tok or not hmac.compare_digest(auth, "Bearer " + tok):
            abort(401)
        usage.flush()
        with db.unscoped() as c:
            rows = c.execute("""SELECT c.slug AS customer, COALESCE(SUM(u.requests), 0)::bigint AS requests,
                                       (SELECT COUNT(*) FROM usage x WHERE x.customer_id = c.id) AS days
                                FROM customers c LEFT JOIN usage u ON u.customer_id = c.id
                                GROUP BY c.id, c.slug ORDER BY c.slug""").fetchall()
        return jsonify([dict(r) for r in rows])

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
