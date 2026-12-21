#!/usr/bin/env python3
"""paasd - the control plane of our PaaS (Python 3.8+, standard library only).

It is an ordinary customer of our own cloud: it logs in to the cloud API with a tenant account
and runs everything through the container service (vdc-containers). It never calls hubctl or
docker on a host.

    an app  =  one router container (nginx:alpine)  ->  N replica containers
                 campus port <lab-pc>:<fixed>         internal ports on the container hosts

What it does, every PAAS_INTERVAL seconds (the reconcile loop):
  * probes every replica (GET http://<host-ip>:<host-port><health>) and every router
    (GET /__paas/status, nginx stub_status) directly over the tenant subnet;
  * replaces replicas that are in error or fail their health check, and rolls out a new
    image/env one replica at a time (rolling update; stops after 3 failures of a version);
  * keeps the router's upstream list equal to the healthy replicas (pushed with exec + reload);
  * keeps the app's campus port pointing at its router, with the same number when the router moves;
  * autoscale: requests per second at the router -> replicas between min and max;
  * a container host that stops answering (laptop pulled) is evacuated: replacements first,
    then its containers and the host are deleted through the container service;
  * empty container hosts are deleted after PAAS_HOST_IDLE seconds (scale-down procedure);
  * meters requests and replica-seconds per app (for vdc_meter.py, see provider/meter/).

The HTTP API (Bearer token from PAAS_TOKENS) is what the `paas` CLI and the pipelines use:
see README.md in this folder.
"""
import base64
import collections
import concurrent.futures
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def load_env_file(path):
    """KEY=VALUE lines (the service's /etc/paasd/env); the real environment wins"""
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
    except OSError:
        pass


load_env_file(os.environ.get("PAAS_ENV_FILE", "/etc/paasd/env"))


def env(k, d=None):
    v = os.environ.get(k)
    return d if v in (None, "") else v


class Conf:
    api = env("VDC_API", "http://127.0.0.1:36100").rstrip("/")
    containers = env("VDC_CONTAINERS", "").rstrip("/")         # .../addon/containers
    user = env("VDC_USER")
    password = env("VDC_PASS")
    db = env("PAAS_DB", "/var/lib/paasd/paas.db")
    bind = env("PAAS_BIND", "0.0.0.0")
    port = int(env("PAAS_PORT", "8080"))
    tokens_file = env("PAAS_TOKENS", "/etc/paasd/tokens.json")
    databases_file = env("PAAS_DATABASES", "/etc/paasd/databases.json")
    interval = float(env("PAAS_INTERVAL", "10"))
    router_image = env("PAAS_ROUTER_IMAGE", "nginx:alpine")
    router_mb = int(env("PAAS_ROUTER_MB", "64"))
    spare_hosts = int(env("PAAS_SPARE_HOSTS", "0"))             # empty hosts kept warm
    host_idle = int(env("PAAS_HOST_IDLE", "120"))               # s empty before a host is deleted
    grace = int(env("PAAS_GRACE", "90"))                        # s a new container may fail its probe
    fail_probes = int(env("PAAS_FAIL_PROBES", "3"))             # failed probes in a row = unhealthy
    up_samples = int(env("PAAS_UP_SAMPLES", "2"))               # samples above target before scaling up
    down_samples = int(env("PAAS_DOWN_SAMPLES", "6"))           # samples below before scaling down by 1
    cooldown = int(env("PAAS_COOLDOWN", "60"))                  # s between scale-downs
    self_ip = env("PAAS_SELF_IP", "")
    max_failures = 3                                            # failed replicas of one version -> stop


if not Conf.containers:
    u = urllib.parse.urlsplit(Conf.api)
    Conf.containers = f"{u.scheme}://{u.hostname}:8091/addon/containers"

APP_NAME = re.compile(r"^[a-z][a-z0-9-]{0,19}$")
RESERVED_SUFFIX = re.compile(r"-(rt|r[0-9]+)$")
ENVKEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,254}$")


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ------------------------------------------------------------------------------- cloud API
class ApiError(Exception):
    def __init__(self, code, detail):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


class Kit:
    """the tenant's view of the cloud API and the container service"""

    def __init__(self):
        self.token, self.until, self.lock = None, 0, threading.Lock()

    @staticmethod
    def raw(method, url, data=None, headers=None, timeout=60):
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            try:
                detail = json.loads(body).get("detail", body)
            except (ValueError, AttributeError):
                detail = body
            raise ApiError(e.code, detail if isinstance(detail, str) else json.dumps(detail))
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
            raise ApiError(502, f"{url}: {e}")

    def login(self):
        data = urllib.parse.urlencode({"username": Conf.user, "password": Conf.password}).encode()
        r = self.raw("POST", Conf.api + "/auth/token", data, {"Content-Type": "application/x-www-form-urlencoded"})
        self.token, self.until = r["access_token"], time.time() + 7 * 3600      # a login lasts 8 h

    def call(self, method, path, body=None, ok404=False, timeout=60):
        for attempt in (1, 2):
            with self.lock:
                if not self.token or time.time() > self.until:
                    self.login()
                tok = self.token
            url = path if path.startswith("http") else Conf.api + path
            data = json.dumps(body).encode() if body is not None else None
            h = {"Authorization": "Bearer " + tok}
            if data is not None:
                h["Content-Type"] = "application/json"
            try:
                return self.raw(method, url, data, h, timeout)
            except ApiError as e:
                if e.code == 401 and attempt == 1:
                    with self.lock:
                        self.token = None
                    continue
                if e.code == 404 and ok404:
                    return None
                raise

    def ctr(self, method, sub="", body=None, **kw):
        return self.call(method, Conf.containers + sub, body, **kw)


kit = Kit()


# ------------------------------------------------------------------------------- state
SCHEMA = """
CREATE TABLE IF NOT EXISTS apps (name TEXT PRIMARY KEY, image TEXT, port INTEGER, env TEXT, db TEXT,
    health TEXT, cpus REAL, mem_mb INTEGER, replicas INTEGER, min INTEGER, max INTEGER, target_rps REAL,
    gen INTEGER, seq INTEGER, failed_gen INTEGER, campus_port INTEGER, url TEXT,
    requests INTEGER DEFAULT 0, replica_seconds REAL DEFAULT 0, owner TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS events (ts TEXT, app TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS samples (ts REAL, app TEXT, rps REAL, desired INTEGER, healthy INTEGER,
    hosts INTEGER);
CREATE INDEX IF NOT EXISTS samples_app_ts ON samples (app, ts);
CREATE INDEX IF NOT EXISTS events_app ON events (app, ts);
"""


class Store:
    def __init__(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with self.lock:
            self.db.execute(sql, args)

    def app(self, name):
        r = self.q("SELECT * FROM apps WHERE name=?", (name,))
        if not r:
            return None
        a = r[0]
        a["env"] = json.loads(a["env"] or "{}")
        return a

    def apps(self):
        out = self.q("SELECT * FROM apps ORDER BY name")
        for a in out:
            a["env"] = json.loads(a["env"] or "{}")
        return out

    def event(self, app, msg):
        log(f"[{app}] {msg}")
        self.x("INSERT INTO events VALUES (?,?,?)", (now_iso(), app, msg))


store = None


def databases():
    try:
        with open(Conf.databases_file) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------------------- router
def router_conf(app, endpoints, allow):
    ups = "\n".join(f"    server {ip}:{port} max_fails=2 fail_timeout=10s;" for ip, port in sorted(endpoints))
    if not ups:
        ups = "    server 127.0.0.1:1 down;"
    return f"""# written by paasd for app {app}
upstream paas_app {{
{ups}
    keepalive 16;
}}
server {{
    listen 80 default_server;
    client_max_body_size 10m;
    location = /__paas/status {{
        stub_status;
        access_log off;
        allow 127.0.0.1;
        allow {allow};
        deny all;
    }}
    location / {{
        proxy_pass http://paas_app;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_connect_timeout 2s;
        proxy_read_timeout 60s;
        proxy_next_upstream error timeout http_502 http_503;
        proxy_next_upstream_tries 3;
        add_header X-Paas-App {app} always;
    }}
}}
"""


ROUTER_BOOT = 'echo "$PAAS_ROUTER_CONF" | base64 -d > /etc/nginx/conf.d/default.conf && exec nginx -g "daemon off;"'

# A router that pulls its own config: every 3 s it asks paasd (PAAS_CONF_URL, over the tenant subnet)
# for the upstream list, sending the md5 of what it has; on a change it checks and reloads nginx, and
# keeps the old file if the new one doesn't pass `nginx -t`. nginx stays PID 1. This needs no
# `exec` through the container service: the kit's vdc-host rejects an exec with more than one
# argument ("vdc-host: 3", evidence/router-502.md), and the routers made before this one used it.
ROUTER_PULL = ('C=/etc/nginx/conf.d/default.conf; echo "$PAAS_ROUTER_CONF" | base64 -d > $C; '
               '( while sleep 3; do h=$(md5sum $C | cut -c1-32); '
               'if wget -q -T 3 -O /tmp/c.new "$PAAS_CONF_URL&have=$h" && [ -s /tmp/c.new ] && ! cmp -s /tmp/c.new $C; '
               'then cp $C /tmp/c.old; cp /tmp/c.new $C; if nginx -t -q; then nginx -s reload; else cp /tmp/c.old $C; fi; '
               'fi; done ) & exec nginx -g "daemon off;"')


def md5(s):
    return hashlib.md5(s.encode()).hexdigest()


_router_key = None


def router_token(app):
    """what a router shows to fetch its config: HMAC of the app name with a key kept next to the database"""
    global _router_key
    if _router_key is None:
        path = os.path.join(os.path.dirname(os.path.abspath(store.path)), "router.key")
        if not os.path.exists(path):
            with open(path, "w") as f:
                f.write(secrets.token_hex(32))
            os.chmod(path, 0o600)
        with open(path) as f:
            _router_key = f.read().strip().encode()
    return hmac.new(_router_key, app.encode(), hashlib.sha256).hexdigest()[:32]


def router_pull(app, token, have):
    """GET /v1/router/<app>/conf: (status, body). Records what the router has now."""
    if not hmac.compare_digest(str(token or ""), router_token(app)):
        return 403, "forbidden\n"
    if have:
        ctl.router_have[app] = (have, time.time())
    conf = ctl.desired.get(app)
    if conf is None:
        return 503, "not yet\n"                    # paasd just started: the router keeps what it has
    return 200, conf


def b64(s):
    return base64.b64encode(s.encode()).decode()


# ------------------------------------------------------------------------------- probes
def http_get(url, timeout=3):
    req = urllib.request.Request(url, headers={"User-Agent": "paasd-probe"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(65536).decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, socket.timeout, ConnectionError, OSError):
        return None, ""


def stub_requests(text):
    """nginx stub_status -> total requests (3rd number of the 3rd line)"""
    lines = text.strip().splitlines()
    try:
        return int(lines[2].split()[2])
    except (IndexError, ValueError):
        return None


# ------------------------------------------------------------------------------- controller
class Controller:
    def __init__(self):
        self.fails = collections.Counter()            # container -> failed probes in a row
        self.first_running = {}                       # container -> when it was first seen running
        self.pushed = {}                              # router -> hash of the config it has
        self.desired = {}                             # app -> the router config it should have
        self.router_have = {}                         # app -> (md5 its router reported, when)
        self.last_req = {}                            # app -> (ts, requests counter of its router)
        self.hist = collections.defaultdict(lambda: collections.deque(maxlen=max(Conf.up_samples, Conf.down_samples)))
        self.last_change = {}                         # app -> ts of the last autoscale change
        self.version_failures = collections.Counter()  # (app, gen) -> replicas that failed
        self.suspect = collections.Counter()          # host -> ticks in a row nothing on it answered
        self.evacuating = set()                       # hosts being emptied
        self.empty_since = {}
        self.view = {}                                # app -> status for the API
        self.hosts_view = []
        self.locks = collections.defaultdict(threading.Lock)
        self.last_tick = 0
        self.last_error = None
        self.replica_mb = None
        self.allow = Conf.self_ip or None
        self.created = False
        self.max_hosts = None

    # ---- setup
    def sizing(self):
        """a replica takes just over half of a container host, so two never share one host"""
        if self.replica_mb:
            return self.replica_mb
        cfg = kit.ctr("GET", "/config")
        self.max_hosts = int(cfg.get("max_hosts") or 0)
        flavors = {f["name"]: f for f in kit.call("GET", "/tenant/flavors")}
        free = flavors[cfg["host_flavor"]]["mem_mb"] - cfg["reserve_mb"]
        self.replica_mb = max(64, min(free // 2 + 1, free - Conf.router_mb))
        log(f"container hosts: {cfg['host_flavor']}, {free} MB for containers -> {self.replica_mb} MB per replica")
        return self.replica_mb

    def my_ip(self):
        if not self.allow:
            u = urllib.parse.urlsplit(Conf.api)
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect((u.hostname, u.port or 80))
                self.allow = s.getsockname()[0]
            finally:
                s.close()
            log(f"routers allow /__paas/status from {self.allow}")
        return self.allow

    # ---- the loop
    def run(self):
        while True:
            t0 = time.time()
            try:
                self.tick()
                self.last_error = None
            except Exception as e:                        # keep going: the next tick tries again
                self.last_error = f"{type(e).__name__}: {e}"
                log("tick failed:", self.last_error)
                traceback.print_exc()
            self.last_tick = time.time()
            time.sleep(max(1.0, Conf.interval - (time.time() - t0)))

    def tick(self):
        ctrs = {c["name"]: c for c in kit.ctr("GET")}
        hosts = {h["name"]: h for h in kit.ctr("GET", "/hosts")}
        ports = kit.call("GET", "/tenant/ports")
        apps = store.apps()
        self.created = False                              # set when this tick asks for a container
        self.hosts_view = list(hosts.values())
        probes = self.probe(apps, ctrs, hosts)
        dead = self.find_dead_hosts(ctrs, hosts, probes)
        frozen = self.evacuate(ctrs, hosts, dead)
        for a in apps:
            with self.locks[a["name"]]:
                a = store.app(a["name"])                  # the API may have changed it meanwhile
                if a:
                    try:
                        self.reconcile(a, ctrs, hosts, ports, probes, dead | self.evacuating, frozen)
                    except ApiError as e:
                        store.event(a["name"], f"reconcile: {e}")
        self.scale_down_hosts(ctrs, hosts, dead)
        store.x("DELETE FROM samples WHERE ts < ?", (time.time() - 7 * 86400,))

    # ---- probing
    def probe(self, apps, ctrs, hosts):
        jobs = {}
        for a in apps:
            for c in self.containers_of(a["name"], ctrs):
                h = hosts.get(c.get("host") or "")
                if c["status"] != "running" or not h or not h.get("ip") or not c["ports"]:
                    continue
                hp = c["ports"][0].get("host_port")
                path = "/__paas/status" if c["name"].endswith("-rt") else (a["health"] or "/")
                jobs[c["name"]] = f"http://{h['ip']}:{hp}{path}"
        out = {}
        if jobs:
            with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
                for name, (code, body) in zip(jobs, ex.map(http_get, jobs.values())):
                    ok = code is not None and code < 500
                    out[name] = (ok, body)
                    now = time.time()
                    self.first_running.setdefault(name, now)
                    self.fails[name] = 0 if ok else self.fails[name] + 1
        return out

    @staticmethod
    def containers_of(app, ctrs):
        return [c for n, c in ctrs.items() if n == f"{app}-rt" or re.fullmatch(rf"{re.escape(app)}-r[0-9]+", n)]

    def unhealthy(self, name):
        started = self.first_running.get(name)
        return (started is not None and time.time() - started > Conf.grace
                and self.fails[name] >= Conf.fail_probes)

    # ---- lost laptops
    def find_dead_hosts(self, ctrs, hosts, probes):
        dead = set()
        for name, h in hosts.items():
            if h["status"] != "ready":
                continue
            mine = [c for c in ctrs.values() if c.get("host") == name and c["name"] in probes]
            if not mine or any(probes[c["name"]][0] for c in mine):
                self.suspect.pop(name, None)
                continue
            self.suspect[name] += 1
            if self.suspect[name] < Conf.fail_probes:
                continue
            # nothing on it answers: ask the container service whether the host itself answers SSH
            live = kit.ctr("GET", f"/{mine[0]['name']}?state=true", ok404=True) or {}
            if live.get("state") == "unknown":
                if name not in self.evacuating:
                    store.event("-", f"container host {name} does not answer (laptop gone?): evacuating it")
                dead.add(name)
            else:
                self.suspect[name] = 0
        return dead

    def evacuate(self, ctrs, hosts, dead):
        """a lost host: its containers are deleted, then the host itself (status 'deleting', so the
        container service no longer places anything there). Until then no new container is created
        (frozen), so a replacement can't land on the dead host; the healthy replicas elsewhere keep
        serving meanwhile. Returns whether creations are frozen."""
        self.evacuating |= dead
        frozen = False
        placing = any(c["status"] == "creating" and not c.get("host") for c in ctrs.values())
        for name in sorted(self.evacuating):
            h = hosts.get(name)
            if not h or h["status"] == "deleting":
                self.evacuating.discard(name)
                store.event("-", f"container host {name} is gone from placement")
                continue
            on = [c for c in ctrs.values() if c.get("host") == name]
            if placing:
                frozen = True
                continue
            left = [c for c in on if c["status"] not in ("deleting", "creating")]
            if on:
                frozen = True
                for c in left:
                    store.event("-", f"removing {c['name']} from lost host {name}")
                    kit.ctr("DELETE", f"/{c['name']}", ok404=True)
            else:
                store.event("-", f"deleting empty lost host {name}")
                try:
                    kit.ctr("DELETE", f"/hosts/{name}", ok404=True)
                except ApiError as e:
                    store.event("-", f"delete host {name}: {e}")
                frozen = True
        return frozen

    # ---- one app
    def reconcile(self, a, ctrs, hosts, ports, probes, lost, frozen):
        name, gen, want = a["name"], a["gen"], a["replicas"]
        router = ctrs.get(f"{name}-rt")
        replicas = [c for c in self.containers_of(name, ctrs) if c["name"] != f"{name}-rt"]

        def rgen(c):
            try:
                return int(c["env"].get("PAAS_GEN", "0"))
            except ValueError:
                return 0

        def healthy(c):
            p = probes.get(c["name"])
            return c["status"] == "running" and c.get("host") not in lost and p is not None and p[0]

        # 1. broken replicas go (error, or failing its probe after the grace period)
        alive = []
        for c in replicas:
            if c["status"] == "deleting" or c.get("host") in lost:
                continue
            if c["status"] == "error" or (c["status"] == "running" and self.unhealthy(c["name"])):
                why = c.get("error") or f"failed {self.fails[c['name']]} health checks"
                store.event(name, f"replacing {c['name']} (version {rgen(c)}): {why}")
                self.version_failures[(name, rgen(c))] += 1
                if rgen(c) == gen and self.version_failures[(name, gen)] >= Conf.max_failures and a["failed_gen"] != gen:
                    store.x("UPDATE apps SET failed_gen=? WHERE name=?", (gen, name))
                    a["failed_gen"] = gen
                    store.event(name, f"version {gen} failed {Conf.max_failures} times: rollout stopped, "
                                      "the previous version keeps running")
                kit.ctr("DELETE", f"/{c['name']}", ok404=True)
                self.forget(c["name"])
                continue
            alive.append(c)

        failed = a["failed_gen"] == gen
        cur = [c for c in alive if rgen(c) == gen]
        old = [c for c in alive if rgen(c) != gen]
        pending = [c for c in cur if not healthy(c)]
        healthy_all = [c for c in alive if healthy(c)]

        # 2. replicas: scale, or roll a new version out one at a time
        if failed:
            for c in cur:
                if c["status"] != "creating":
                    kit.ctr("DELETE", f"/{c['name']}", ok404=True)
            if not old and not cur and want > 0:
                pass                                    # nothing runs: the app is down until a new deploy
        elif old:
            if pending:
                pass                                    # wait for the new replica
            elif len(cur) >= want or (len(cur) + len(old) >= want and len(healthy_all) >= 2):
                victim = sorted(old, key=lambda c: (healthy(c), c["name"]))[0]
                store.event(name, f"rolling update: removing {victim['name']} (version {rgen(victim)})")
                kit.ctr("DELETE", f"/{victim['name']}", ok404=True)
                self.forget(victim["name"])
            elif not frozen:
                self.create_replica(a)
        else:
            if len(cur) < want and not frozen:
                n = want - len(cur)
                for _ in range(n):
                    self.create_replica(a)
            elif len(cur) > want:
                extra = sorted(cur, key=lambda c: (healthy(c), -int(c["name"].rsplit("-r", 1)[1])))[:len(cur) - want]
                for c in extra:
                    if c["status"] == "creating":
                        continue
                    store.event(name, f"scale down: removing {c['name']}")
                    kit.ctr("DELETE", f"/{c['name']}", ok404=True)
                    self.forget(c["name"])

        # 3. the router
        endpoints = []
        for c in healthy_all:
            h = hosts.get(c["host"])
            if h and h.get("ip") and c["ports"]:
                endpoints.append((h["ip"], c["ports"][0]["host_port"]))
        conf = router_conf(name, endpoints, self.my_ip())
        self.desired[name] = conf
        want_hash = md5(conf)
        rps = None
        rok = False
        routed = False                                  # the router has today's upstream list
        pull = bool(router and (router.get("env") or {}).get("PAAS_CONF_URL"))
        if router and router.get("host") in lost:
            router = None                               # evacuate() deletes it; recreated afterwards
        elif router and (router["status"] == "error" or (router["status"] == "running" and self.unhealthy(router["name"]))):
            store.event(name, f"router {router['name']} broken ({router.get('error') or 'no answer'}): recreating")
            kit.ctr("DELETE", f"/{router['name']}", ok404=True)
            self.forget(router["name"])
            router = None
        elif router is None and endpoints and not frozen and f"{name}-rt" not in ctrs:
            store.event(name, "creating the router")
            self.created = True
            url = f"http://{self.my_ip()}:{Conf.port}/v1/router/{name}/conf?t={router_token(name)}"
            kit.ctr("POST", "", {"name": f"{name}-rt", "image": Conf.router_image, "command": ["sh", "-c", ROUTER_PULL],
                                 "env": {"PAAS_APP": name, "PAAS_ROUTER_CONF": b64(conf), "PAAS_CONF_URL": url},
                                 "cpus": 0.5, "mem_mb": Conf.router_mb, "ports": [80], "expose": "internal"})
            self.pushed[f"{name}-rt"] = want_hash
            self.router_have.pop(name, None)
        elif router and router["status"] == "running" and router["name"] in probes and probes[router["name"]][0]:
            rok = True
            body = probes[router["name"]][1]
            total = stub_requests(body)
            if total is not None:
                rps = self.count_requests(a, total)
            if pull:
                have = self.router_have.get(name)
                if have and time.time() - have[1] <= 6 * max(Conf.interval, 5):
                    routed = have[0] == want_hash
                    if routed and self.pushed.get(router["name"]) != want_hash:
                        self.pushed[router["name"]] = want_hash
                        store.event(name, f"router now sends to {len(endpoints)} replica(s): "
                                          + ", ".join(f"{i}:{p}" for i, p in sorted(endpoints)))
                else:
                    # it never fetched, or stopped: it serves the config it was created with
                    routed = self.pushed.get(router["name"]) == want_hash
                    started = self.first_running.get(router["name"])
                    if not routed and endpoints and not frozen and started and time.time() - started > Conf.grace:
                        store.event(name, "router does not fetch its config from paasd (can the container hosts "
                                          "reach PAAS_SELF_IP:PAAS_PORT?): replacing it with the new upstreams")
                        kit.ctr("DELETE", f"/{router['name']}", ok404=True)
                        self.forget(router["name"])
                        rok = False
            elif self.pushed.get(router["name"]) == want_hash:
                routed = True
            elif endpoints and not frozen:
                # a router from before the pull version: it can only change through exec, which the
                # kit's vdc-host refuses; replace it once by a pulling router (same campus port)
                store.event(name, "router of the old kind: replacing it by one that pulls its config")
                kit.ctr("DELETE", f"/{router['name']}", ok404=True)
                self.forget(router["name"])
                rok = False
            if rok:
                self.ensure_port(a, router, hosts, ports)

        # 4. autoscale
        if rps is not None and (a["target_rps"] or 0) > 0 and not failed:
            self.autoscale(a, rps)

        # 5. metering and the status the API shows
        dt = Conf.interval
        if healthy_all:
            store.x("UPDATE apps SET replica_seconds = replica_seconds + ? WHERE name=?", (len(healthy_all) * dt, name))
        ready_hosts = sum(1 for h in hosts.values() if h["status"] == "ready" and h["name"] not in lost)
        store.x("INSERT INTO samples VALUES (?,?,?,?,?,?)",
                (time.time(), name, rps if rps is not None else -1, want, len(healthy_all), ready_hosts))
        routing_pending = want > 0 and (not rok or not routed or len(endpoints) < want)
        rollout = "failed" if failed else ("in progress" if old or pending or len(cur) != want or routing_pending else "done")
        self.view[name] = dict(
            rollout=rollout, healthy=len(healthy_all), rps=rps,
            router=dict(name=f"{name}-rt", ok=rok, host=(router or {}).get("host")),
            replicas=[dict(name=c["name"], version=rgen(c), host=c.get("host"), status=c["status"],
                           healthy=healthy(c)) for c in sorted(alive, key=lambda c: c["name"])],
            hosts=sorted({c.get("host") for c in alive if c.get("host")}))

    def forget(self, cname):
        self.fails.pop(cname, None)
        self.first_running.pop(cname, None)
        self.pushed.pop(cname, None)
        if cname.endswith("-rt"):
            self.router_have.pop(cname[:-3], None)

    def create_replica(self, a):
        seq = (a["seq"] or 0) + 1
        a["seq"] = seq
        store.x("UPDATE apps SET seq=? WHERE name=?", (seq, a["name"]))
        env = dict(a["env"])
        db = a.get("db")
        if db:
            url = databases().get(db)
            if url:
                env["DATABASE_URL"] = url
        env.update(PAAS_APP=a["name"], PAAS_GEN=str(a["gen"]), PORT=str(a["port"]))
        body = {"name": f"{a['name']}-r{seq}", "image": a["image"], "env": env, "cpus": a["cpus"] or 0.5,
                "mem_mb": a["mem_mb"] or self.sizing(), "ports": [a["port"]], "expose": "internal"}
        store.event(a["name"], f"creating replica {body['name']} ({a['image']}, version {a['gen']})")
        self.created = True
        try:
            kit.ctr("POST", "", body)
        except ApiError as e:
            store.event(a["name"], f"could not create {body['name']}: {e.detail}")

    def count_requests(self, a, total):
        name, t = a["name"], time.time()
        last = self.last_req.get(name)
        self.last_req[name] = (t, total)
        if not last:
            return None
        lt, lv = last
        delta = total - lv if total >= lv else total    # a new router counts from zero
        delta = max(0, delta - 1)                       # our own probe
        if delta:
            store.x("UPDATE apps SET requests = requests + ? WHERE name=?", (delta, name))
        return round(delta / max(1e-6, t - lt), 2)

    def ensure_port(self, a, router, hosts, ports):
        h = hosts.get(router.get("host") or "")
        if not h or not router["ports"]:
            return
        hp = router["ports"][0]["host_port"]
        mine = [p for p in ports if a["campus_port"] and p["campus_port"] == a["campus_port"]]
        if mine and mine[0]["target"] == h["name"] and int(mine[0]["port"]) == int(hp):
            if not a["url"]:
                store.x("UPDATE apps SET url=? WHERE name=?", (f"http://{mine[0]['connect']}/", a["name"]))
            return
        if mine:
            store.event(a["name"], f"router moved to {h['name']}: re-pointing campus port {a['campus_port']}")
            kit.call("DELETE", f"/tenant/ports/{a['campus_port']}", ok404=True)
        body = {"target": h["name"], "port": hp, "protocol": "tcp"}
        if a["campus_port"]:
            body["campus_port"] = a["campus_port"]
        r = kit.call("POST", "/tenant/ports", body)
        url = f"http://{r['connect']}/"
        store.x("UPDATE apps SET campus_port=?, url=? WHERE name=?", (r["campus_port"], url, a["name"]))
        store.event(a["name"], f"campus port {r['connect']} -> {h['name']}:{hp} (router)")

    def autoscale(self, a, rps):
        name, cur = a["name"], a["replicas"]
        lo, hi = max(1, a["min"] or 1), max(1, a["max"] or cur)
        want = min(hi, max(lo, math.ceil(rps / a["target_rps"]) if rps > 0 else lo))
        hist = self.hist[name]
        hist.append(want)
        t = time.time()
        recent_up = list(hist)[-Conf.up_samples:]
        recent_down = list(hist)[-Conf.down_samples:]
        new = cur
        if len(recent_up) == Conf.up_samples and all(w > cur for w in recent_up):
            new = min(recent_up)
        elif (len(recent_down) == Conf.down_samples and all(w < cur for w in recent_down)
              and t - self.last_change.get(name, 0) >= Conf.cooldown):
            new = cur - 1
        if new != cur:
            self.last_change[name] = t
            store.x("UPDATE apps SET replicas=? WHERE name=?", (new, name))
            store.event(name, f"autoscale: {rps} req/s at the router, target {a['target_rps']}/replica: "
                              f"replicas {cur} -> {new}")

    # ---- scale-down procedure for container hosts
    def scale_down_hosts(self, ctrs, hosts, dead):
        """the scale-down procedure: a host with no container for PAAS_HOST_IDLE seconds is deleted
        (DELETE /addon/containers/hosts/NAME), except PAAS_SPARE_HOSTS empty ones kept warm; a host
        whose setup failed (status error) goes at once. Missing spares are added (POST .../hosts)."""
        if self.created or any(c["status"] == "creating" for c in ctrs.values()) or self.evacuating:
            return                                       # a placement may be choosing an empty host now
        t = time.time()
        empty = []
        for name, h in hosts.items():
            if h["status"] in ("ready", "error") and not h["containers"] and not h["stacks"]:
                self.empty_since.setdefault(name, t)
                empty.append(name)
            else:
                self.empty_since.pop(name, None)
        spare = [n for n in empty if hosts[n]["status"] == "ready"]
        for n in sorted(empty, key=lambda n: self.empty_since[n]):
            if hosts[n]["status"] == "ready":
                if len(spare) <= Conf.spare_hosts or t - self.empty_since[n] < Conf.host_idle:
                    continue
                spare.remove(n)
            store.event("-", f"scale-down: container host {n} ({hosts[n]['status']}) empty for "
                             f"{int(t - self.empty_since[n])} s: deleting it")
            try:
                kit.ctr("DELETE", f"/hosts/{n}", ok404=True)
                self.empty_since.pop(n, None)
            except ApiError as e:
                store.event("-", f"delete host {n}: {e}")
        starting = [h for h in hosts.values() if h["status"] in ("creating", "setting-up")]
        alive = [h for h in hosts.values() if h["status"] not in ("deleting", "error")]
        if len(spare) + len(starting) < Conf.spare_hosts and len(alive) < (self.max_hosts or 0):
            store.event("-", f"adding a spare container host ({len(spare)} ready, {Conf.spare_hosts} wanted)")
            try:
                kit.ctr("POST", "/hosts")
            except ApiError as e:
                store.event("-", f"add host: {e}")


ctl = Controller()


# ------------------------------------------------------------------------------- HTTP API
class Fail(Exception):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code, self.detail = code, detail


def tokens():
    try:
        with open(Conf.tokens_file) as f:
            return json.load(f)                 # {"<token>": {"user": "ci", "role": "deploy"|"read"}}
    except (OSError, ValueError):
        t = env("PAAS_TOKEN")
        return {t: {"user": "admin", "role": "deploy"}} if t else {}


def app_out(a):
    v = ctl.view.get(a["name"], {})
    return dict(name=a["name"], image=a["image"], port=a["port"], db=a["db"], health=a["health"],
                cpus=a["cpus"], mem_mb=a["mem_mb"] or ctl.replica_mb, replicas=a["replicas"],
                autoscale=dict(min=a["min"], max=a["max"], target_rps=a["target_rps"]),
                version=a["gen"], url=a["url"], campus_port=a["campus_port"],
                rollout=v.get("rollout", "pending"), healthy=v.get("healthy", 0), rps=v.get("rps"),
                router=v.get("router"), instances=v.get("replicas", []), hosts=v.get("hosts", []),
                env_keys=sorted(a["env"]), owner=a["owner"], created=a["created"], updated=a["updated"])


def check_name(name):
    if not APP_NAME.match(name) or RESERVED_SUFFIX.search(name):
        raise Fail(422, "app name: a-z, 0-9 and -, starting with a letter, at most 20, not ending in -rt or -r<n>")


def check_env(e):
    if not isinstance(e, dict) or not all(isinstance(k, str) and ENVKEY.match(k) and isinstance(v, str) and len(v) <= 4096
                                          for k, v in e.items()):
        raise Fail(422, 'env: {"NAME": "value"}')
    if any(k.startswith("PAAS_") or k in ("PORT", "DATABASE_URL") for k in e):
        raise Fail(422, "env: PAAS_*, PORT and DATABASE_URL are set by the platform")


def deploy(name, b, who):
    check_name(name)
    with ctl.locks[name]:                       # not while the reconcile loop works on this app
        return _deploy(name, b, who)


def _deploy(name, b, who):
    a = store.app(name)
    new = a is None
    if new:
        if not b.get("image"):
            raise Fail(422, "image is needed for a new app")
        a = dict(name=name, image=None, port=8080, env={}, db=None, health="/", cpus=0.5, mem_mb=None, replicas=1,
                 min=1, max=1, target_rps=0, gen=0, seq=0, failed_gen=None, campus_port=None, url=None,
                 owner=who, created=now_iso())
    before = (a["image"], a["port"], json.dumps(a["env"], sort_keys=True), a["db"], a["health"], a["cpus"], a["mem_mb"])
    if "image" in b:
        if not isinstance(b["image"], str) or not IMAGE.match(b["image"]):
            raise Fail(422, "image: e.g. nginx:alpine or ghcr.io/org/app:sha")
        a["image"] = b["image"]
    if "port" in b:
        if not isinstance(b["port"], int) or not 1 <= b["port"] <= 65535:
            raise Fail(422, "port: the port the app listens on")
        a["port"] = b["port"]
    if "env" in b:
        check_env(b["env"])
        a["env"] = b["env"]
    if "db" in b:
        if b["db"] and b["db"] not in databases():
            raise Fail(422, f"db: no database {b['db']} (have: {', '.join(databases()) or 'none'})")
        a["db"] = b["db"] or None
    if "health" in b:
        if not isinstance(b["health"], str) or not b["health"].startswith("/"):
            raise Fail(422, "health: a path such as /healthz")
        a["health"] = b["health"]
    for k, lo, hi in (("cpus", 0.1, 4), ("mem_mb", 32, 4096)):
        if b.get(k) is not None:
            try:
                v = float(b[k]) if k == "cpus" else int(b[k])
            except (TypeError, ValueError):
                raise Fail(422, f"{k}: a number")
            if not lo <= v <= hi:
                raise Fail(422, f"{k}: {lo}-{hi}")
            a[k] = v
    if "replicas" in b:
        set_scale(a, b["replicas"])
    after = (a["image"], a["port"], json.dumps(a["env"], sort_keys=True), a["db"], a["health"], a["cpus"], a["mem_mb"])
    changed = after != before
    if changed:
        a["gen"] = (a["gen"] or 0) + 1
        a["failed_gen"] = None
    a["updated"] = now_iso()
    store.x("""INSERT OR REPLACE INTO apps (name,image,port,env,db,health,cpus,mem_mb,replicas,min,max,target_rps,
               gen,seq,failed_gen,campus_port,url,requests,replica_seconds,owner,created,updated)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,
               COALESCE((SELECT requests FROM apps WHERE name=?),0),
               COALESCE((SELECT replica_seconds FROM apps WHERE name=?),0),?,?,?)""",
            (name, a["image"], a["port"], json.dumps(a["env"]), a["db"], a["health"], a["cpus"], a["mem_mb"],
             a["replicas"], a["min"], a["max"], a["target_rps"], a["gen"], a["seq"], a["failed_gen"],
             a["campus_port"], a["url"], name, name, a["owner"], a["created"], a["updated"]))
    if new:
        store.event(name, f"created by {who}: {a['image']}, {a['replicas']} replica(s)")
    elif changed:
        store.event(name, f"deploy by {who}: version {a['gen']} ({a['image']}): rolling update")
    return store.app(name)


def set_scale(a, n):
    if not isinstance(n, int) or not 0 <= n <= 20:
        raise Fail(422, "replicas: 0-20")
    a["replicas"] = n
    a["min"] = min(a.get("min") or 1, max(n, 1))
    a["max"] = max(a.get("max") or 1, n)


class Handler(BaseHTTPRequestHandler):
    server_version = "paasd/1"

    def log_message(self, fmt, *args):
        pass

    def send(self, code, obj, ctype="application/json"):
        body = (json.dumps(obj, indent=1) if ctype == "application/json" else obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            b = json.loads(self.rfile.read(n))
        except ValueError:
            raise Fail(400, "the body is not JSON")
        if not isinstance(b, dict):
            raise Fail(400, "the body must be an object")
        return b

    def handle_any(self, m):
        u = urllib.parse.urlsplit(self.path)
        p = [x for x in u.path.split("/") if x]
        query = dict(urllib.parse.parse_qsl(u.query))
        try:
            if p == ["healthz"]:
                age = time.time() - ctl.last_tick if ctl.last_tick else None
                ok = age is not None and age < 6 * Conf.interval + 60
                return self.send(200 if ok else 503, {"ok": ok, "last_tick_s": age, "error": ctl.last_error})
            if len(p) == 4 and p[:2] == ["v1", "router"] and p[3] == "conf" and m == "GET":
                code, body = router_pull(p[2], query.get("t"), query.get("have"))
                return self.send(code, body, "text/plain")
            auth = self.headers.get("Authorization", "")
            who = tokens().get(auth[7:]) if auth.startswith("Bearer ") else None
            if not who:
                raise Fail(401, "log in: Authorization: Bearer <PaaS token>")
            if m != "GET" and who.get("role") != "deploy":
                raise Fail(403, "this token can only read")
            if p[-1:] == ["env"] and who.get("role") != "deploy":
                raise Fail(403, "env values need a deploy token")
            return self.send(*self.route(m, p, query, who["user"]))
        except Fail as e:
            self.send(e.code, {"detail": e.detail})
        except ApiError as e:
            self.send(502 if e.code >= 500 else 409, {"detail": f"cloud: {e.detail}"})
        except Exception as e:
            traceback.print_exc()
            self.send(500, {"detail": f"{type(e).__name__}: {e}"})

    def route(self, m, p, query, who):
        if p == ["v1", "apps"] and m == "GET":
            return 200, [app_out(a) for a in store.apps()]
        if p == ["v1", "usage"] and m == "GET":
            return 200, [dict(app=a["name"], requests=a["requests"], replica_hours=round(a["replica_seconds"] / 3600, 4),
                              healthy_now=ctl.view.get(a["name"], {}).get("healthy", 0)) for a in store.apps()]
        if p == ["v1", "hosts"] and m == "GET":
            return 200, [dict(name=h["name"], status=h["status"], ip=h["ip"], free_mb=h["free_mb"],
                              containers=h["containers"], evacuating=h["name"] in ctl.evacuating)
                         for h in ctl.hosts_view]
        if p == ["v1", "databases"] and m == "GET":
            return 200, sorted(databases())
        if p == ["v1", "status"] and m == "GET":
            return 200, dict(last_tick_s=round(time.time() - ctl.last_tick, 1) if ctl.last_tick else None,
                             error=ctl.last_error, replica_mb=ctl.replica_mb, evacuating=sorted(ctl.evacuating),
                             api=Conf.api, containers=Conf.containers)
        if len(p) < 3 or p[:2] != ["v1", "apps"]:
            raise Fail(404, "no such route (see README.md)")
        name, rest = p[2], p[3:]
        if rest == [] and m == "PUT":
            return 200, app_out(deploy(name, self.body(), who))
        a = store.app(name)
        if not a:
            raise Fail(404, f"no app {name}")
        if rest == [] and m == "GET":
            return 200, app_out(a)
        if rest == [] and m == "DELETE":
            return 202, self.delete_app(a, who)
        if rest == ["scale"] and m == "POST":
            b = self.body()
            with ctl.locks[name]:
                set_scale(a, b.get("replicas"))
                if not b.get("keep_autoscale"):
                    a["target_rps"] = 0
                store.x("UPDATE apps SET replicas=?, min=?, max=?, target_rps=?, updated=? WHERE name=?",
                        (a["replicas"], a["min"], a["max"], a["target_rps"], now_iso(), name))
            store.event(name, f"scale by {who}: {a['replicas']} replica(s)" + ("" if a["target_rps"] else ", autoscale off"))
            return 200, app_out(store.app(name))
        if rest == ["autoscale"] and m == "POST":
            b = self.body()
            try:
                lo, hi, t = int(b["min"]), int(b["max"]), float(b.get("target_rps", 0))
            except (KeyError, TypeError, ValueError):
                raise Fail(422, "min, max (replicas) and target_rps (requests per second per replica; 0 = off)")
            if not 1 <= lo <= hi <= 20 or t < 0:
                raise Fail(422, "1 <= min <= max <= 20, target_rps >= 0")
            with ctl.locks[name]:
                r = min(hi, max(lo, a["replicas"]))
                store.x("UPDATE apps SET min=?, max=?, target_rps=?, replicas=?, updated=? WHERE name=?",
                        (lo, hi, t, r, now_iso(), name))
            store.event(name, f"autoscale by {who}: {lo}-{hi} replicas, {t} req/s per replica")
            return 200, app_out(store.app(name))
        if rest == ["env"] and m == "GET":
            return 200, a["env"]
        if rest == ["env"] and m == "PATCH":
            b = self.body()
            e = dict(a["env"])
            e.update(b.get("set") or {})
            for k in b.get("unset") or []:
                e.pop(k, None)
            check_env(e)
            return 200, app_out(deploy(name, {"env": e}, who))
        if rest == ["logs"] and m == "GET":
            tail = max(1, min(int(query.get("tail", "100") or 100), 2000))
            ctrs = [c for c in kit.ctr("GET") if c["name"] == f"{name}-rt" or re.fullmatch(rf"{re.escape(name)}-r[0-9]+", c["name"])]
            out = []
            for c in sorted(ctrs, key=lambda c: c["name"]):
                if query.get("router") != "1" and c["name"].endswith("-rt"):
                    continue
                r = kit.ctr("GET", f"/{c['name']}/logs?tail={tail}", ok404=True) or {}
                out += [f"{c['name']} | {line}" for line in (r.get("logs") or "").splitlines()]
            return 200, "\n".join(out) + "\n", "text/plain"
        if rest == ["events"] and m == "GET":
            n = max(1, min(int(query.get("n", "50") or 50), 1000))
            return 200, list(reversed(store.q("SELECT * FROM events WHERE app IN (?, '-') ORDER BY rowid DESC LIMIT ?", (name, n))))
        if rest == ["samples"] and m == "GET":
            since = time.time() - float(query.get("since", "3600") or 3600)
            return 200, store.q("SELECT ts, rps, desired, healthy, hosts FROM samples WHERE app=? AND ts>=? ORDER BY ts",
                                (name, since))
        raise Fail(404, "no such route (see README.md)")

    def delete_app(self, a, who):
        name = a["name"]
        with ctl.locks[name]:
            store.x("DELETE FROM apps WHERE name=?", (name,))
        for c in kit.ctr("GET"):
            if c["name"] == f"{name}-rt" or re.fullmatch(rf"{re.escape(name)}-r[0-9]+", c["name"]):
                if c["status"] not in ("deleting",):
                    kit.ctr("DELETE", f"/{c['name']}", ok404=True)
        if a["campus_port"]:
            kit.call("DELETE", f"/tenant/ports/{a['campus_port']}", ok404=True)
        ctl.view.pop(name, None)
        store.event(name, f"deleted by {who}")
        return {"deleted": name}

    def do_GET(self):
        self.handle_any("GET")

    def do_PUT(self):
        self.handle_any("PUT")

    def do_POST(self):
        self.handle_any("POST")

    def do_PATCH(self):
        self.handle_any("PATCH")

    def do_DELETE(self):
        self.handle_any("DELETE")


def main():
    global store
    if not Conf.user or not Conf.password:
        sys.exit("set VDC_USER and VDC_PASS (the PaaS tenant account)")
    store = Store(Conf.db)
    kit.login()
    ctl.sizing()
    ctl.my_ip()
    threading.Thread(target=ctl.run, daemon=True).start()
    srv = ThreadingHTTPServer((Conf.bind, Conf.port), Handler)
    log(f"paasd on http://{Conf.bind}:{Conf.port}  ->  API {Conf.api}, containers {Conf.containers}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
