#!/usr/bin/env python3
"""Offline tests of paasd's reconcile loop against a stand-in container service and cloud API.

    python3 paas/tests/test_paasd.py        (or: python3 -m pytest paas/tests)

The stand-in places containers like vdc-containers does (the fullest ready host that still fits,
a new host when none fits, up to max_hosts), keeps campus ports like the cloud API, and answers the
probes paasd sends to the replicas and routers. A host can be 'pulled' (it stops answering).
"""
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.update(VDC_USER="paas", VDC_PASS="x", PAAS_GRACE="0", PAAS_HOST_IDLE="0", PAAS_SELF_IP="10.199.20.5",
                  PAAS_DATABASES=os.path.join(tempfile.mkdtemp(), "db.json"))
import paasd  # noqa: E402


class FakeCloud:
    HOST_MB, RESERVE, MAX_HOSTS = 1024, 256, 6

    def __init__(self):
        self.hosts, self.ctrs, self.ports = {}, {}, []
        self.broken_images = set()        # images whose containers never answer
        self.router_conf = {}
        self.router_pulls = True          # routers reach paasd for their config
        self.execs = 0
        self.requests = {}                # router -> requests counter
        self.load = {}                    # app -> requests per tick
        self.n_host = 0

    # ---- the cloud API
    def call(self, method, path, body=None, ok404=False, timeout=60):
        if path == "/tenant/flavors":
            return [{"name": "medium", "mem_mb": self.HOST_MB, "vcpus": 2}]
        if path == "/tenant/ports" and method == "GET":
            return [dict(p) for p in self.ports]
        if path == "/tenant/ports" and method == "POST":
            cp = body.get("campus_port") or 47000 + len(self.ports) + sum(1 for _ in range(0))
            while not body.get("campus_port") and any(p["campus_port"] == cp for p in self.ports):
                cp += 1
            assert not any(p["campus_port"] == cp for p in self.ports), f"campus port {cp} taken"
            p = dict(campus_port=cp, target=body["target"], port=body["port"], connect=f"lab-pc:{cp}")
            self.ports.append(p)
            return p
        m = re.fullmatch(r"/tenant/ports/(\d+)", path)
        if m and method == "DELETE":
            self.ports = [p for p in self.ports if p["campus_port"] != int(m.group(1))]
            return None
        raise AssertionError(f"unexpected API call {method} {path}")

    # ---- the container service
    def free(self, h):
        return self.HOST_MB - self.RESERVE - sum(c["mem_mb"] for c in self.ctrs.values() if c["host"] == h["name"])

    def place(self, mem):
        fits = [h for h in self.hosts.values() if h["status"] == "ready" and self.free(h) >= mem]
        if fits:
            return min(fits, key=self.free)
        if len([h for h in self.hosts.values() if h["status"] != "deleting"]) >= self.MAX_HOSTS:
            return None
        self.n_host += 1
        h = dict(name=f"ctr-paas-{self.n_host}", status="ready", ip=f"10.199.20.{100 + self.n_host}", dead=False)
        self.hosts[h["name"]] = h
        return h

    def ctr(self, method, sub="", body=None, ok404=False, timeout=60):
        if sub == "/config":
            return {"host_flavor": "medium", "reserve_mb": self.RESERVE, "max_hosts": self.MAX_HOSTS}
        if sub == "/hosts" and method == "POST":
            self.n_host += 1
            name = f"ctr-paas-{self.n_host}"
            self.hosts[name] = dict(name=name, status="ready", ip=f"10.199.20.{100 + self.n_host}", dead=False)
            return {"job": "j"}
        if sub == "" and method == "GET":
            return [dict(c, env=dict(c["env"]), ports=[dict(p) for p in c["ports"]]) for c in self.ctrs.values()]
        if sub == "/hosts" and method == "GET":
            return [dict(name=h["name"], status=h["status"], ip=h["ip"], free_mb=self.free(h),
                         containers=[c["name"] for c in self.ctrs.values() if c["host"] == h["name"]], stacks=[])
                    for h in self.hosts.values()]
        if sub == "" and method == "POST":
            assert body["name"] not in self.ctrs, f"{body['name']} exists"
            h = self.place(body["mem_mb"])
            c = dict(name=body["name"], image=body["image"], env=body["env"], mem_mb=body["mem_mb"],
                     host=h["name"] if h else None, status="running" if h else "error",
                     error=None if h else "no host has room", ports=[])
            if h:
                used = {p["host_port"] for x in self.ctrs.values() if x["host"] == h["name"] for p in x["ports"]}
                hp = next(p for p in range(20000, 21000) if p not in used)
                c["ports"] = [{"port": body["ports"][0], "protocol": "tcp", "host_port": hp}]
            self.ctrs[c["name"]] = c
            if body["name"].endswith("-rt"):
                import base64
                self.router_conf[c["name"]] = base64.b64decode(body["env"]["PAAS_ROUTER_CONF"]).decode()
                self.requests[c["name"]] = 0
            return {"job": "j"}
        m = re.fullmatch(r"/hosts/([a-z0-9-]+)", sub)
        if m and method == "DELETE":
            h = self.hosts.get(m.group(1))
            if not h:
                return None
            if any(c["host"] == h["name"] for c in self.ctrs.values()):
                raise paasd.ApiError(409, "host is not empty")
            del self.hosts[h["name"]]
            return {"job": "j"}
        m = re.fullmatch(r"/([a-z0-9-]+)(\?state=true)?", sub)
        if m and method == "DELETE":
            self.ctrs.pop(m.group(1), None)
            return {"job": "j"}
        if m and method == "GET":
            c = self.ctrs.get(m.group(1))
            if not c:
                return None
            return dict(c, state="unknown" if self.hosts[c["host"]]["dead"] else "running")
        m = re.fullmatch(r"/([a-z0-9-]+)/exec", sub)
        if m and method == "POST":
            import base64
            self.execs += 1
            if len(body["command"]) > 1:                  # the kit's vdc-host: `need $# 3` is always 3
                return {"exit_code": 1, "output": "vdc-host: 3\n"}
            return {"exit_code": 0, "output": ""}
        raise AssertionError(f"unexpected container call {method} {sub}")

    # ---- probes from paasd
    def http_get(self, url, timeout=3):
        m = re.fullmatch(r"http://([0-9.]+):(\d+)(/.*)", url)
        ip, hp, path = m.group(1), int(m.group(2)), m.group(3)
        for c in self.ctrs.values():
            h = self.hosts.get(c["host"])
            if h and h["ip"] == ip and c["ports"] and c["ports"][0]["host_port"] == hp:
                if h["dead"] or c["image"] in self.broken_images:
                    return None, ""
                if c["name"].endswith("-rt"):
                    app = c["name"][:-3]
                    url = c["env"].get("PAAS_CONF_URL")
                    if url and self.router_pulls:             # the router's own 3 s loop
                        import hashlib
                        tok = re.search(r"[?&]t=([0-9a-f]+)", url).group(1)
                        have = hashlib.md5(self.router_conf[c["name"]].encode()).hexdigest()
                        code, conf = paasd.router_pull(app, tok, have)
                        if code == 200:
                            self.router_conf[c["name"]] = conf
                    self.requests[c["name"]] += self.load.get(app, 0) + 1
                    n = self.requests[c["name"]]
                    return 200, f"Active connections: 1\nserver accepts handled requests\n {n} {n} {n}\n"
                return 200, "ok"
        return None, ""

    # helpers for the tests
    def replicas(self, app):
        return sorted((c for c in self.ctrs.values() if re.fullmatch(rf"{app}-r\d+", c["name"])), key=lambda c: c["name"])

    def upstreams(self, app):
        return sorted(re.findall(r"server ([0-9.]+:\d+) max_fails", self.router_conf.get(f"{app}-rt", "")))


class PaasdTest(unittest.TestCase):
    def setUp(self):
        self.cloud = FakeCloud()
        paasd.kit = self.cloud
        paasd.http_get = self.cloud.http_get
        paasd.Conf.interval = 10
        paasd.store = paasd.Store(os.path.join(tempfile.mkdtemp(), "paas.db"))
        paasd.ctl = paasd.Controller()
        self.ctl = paasd.ctl

    def ticks(self, n=1):
        for _ in range(n):
            self.ctl.tick()

    def deploy(self, app, **b):
        return paasd.deploy(app, b, "test")

    def test_deploy_spreads_replicas_and_routes(self):
        self.deploy("web", image="nginx:alpine", port=80, replicas=3)
        self.ticks(3)
        reps = self.cloud.replicas("web")
        self.assertEqual(len(reps), 3)
        self.assertEqual(len({c["host"] for c in reps}), 3, "one replica per container host")
        self.assertEqual(len(self.cloud.upstreams("web")), 3, "the router sends to all three")
        a = paasd.store.app("web")
        self.assertTrue(a["url"].startswith("http://lab-pc:"))
        self.assertEqual(self.ctl.view["web"]["rollout"], "done")
        port = a["campus_port"]
        self.ticks(2)
        self.assertEqual(len(self.cloud.ports), 1)
        self.assertEqual(paasd.store.app("web")["campus_port"], port, "the campus port stays")

    def test_router_pulls_config_without_exec(self):
        self.deploy("web", image="app:v1", port=8080, replicas=1)
        self.ticks(3)
        router = self.cloud.ctrs["web-rt"]
        self.assertIn("/v1/router/web/conf?t=", router["env"]["PAAS_CONF_URL"])
        paasd.store.x("UPDATE apps SET replicas=3 WHERE name='web'")
        self.ticks(4)
        self.assertEqual(len(self.cloud.upstreams("web")), 3)
        paasd.store.x("UPDATE apps SET replicas=1 WHERE name='web'")
        self.ticks(4)
        self.assertEqual(len(self.cloud.upstreams("web")), 1)
        self.assertIs(router, self.cloud.ctrs["web-rt"], "the same router the whole time: no outage")
        self.assertEqual(self.cloud.execs, 0, "no exec through the container service")
        self.assertEqual(self.ctl.view["web"]["rollout"], "done")
        self.assertEqual(paasd.router_pull("web", "wrong", None)[0], 403)

    def test_old_router_replaced_once_and_keeps_url(self):
        self.deploy("web", image="app:v1", port=8080, replicas=1)
        self.ticks(3)
        url = paasd.store.app("web")["url"]
        replica = self.cloud.ctrs["web-r1"]
        del self.cloud.ctrs["web-rt"]["env"]["PAAS_CONF_URL"]       # made by the exec version of paasd
        self.ctl.pushed.clear()                                     # paasd restarted
        self.ticks()
        self.assertNotIn("web-rt", self.cloud.ctrs)
        self.ticks(4)
        self.assertIn("PAAS_CONF_URL", self.cloud.ctrs["web-rt"]["env"])
        self.assertIs(replica, self.cloud.ctrs["web-r1"], "replicas untouched")
        self.assertEqual(len(self.cloud.upstreams("web")), 1)
        self.assertEqual(paasd.store.app("web")["url"], url, "same campus URL")
        self.assertEqual(self.ctl.view["web"]["rollout"], "done")

    def test_router_that_cannot_reach_paasd_is_replaced(self):
        self.cloud.router_pulls = False
        self.deploy("web", image="app:v1", port=8080, replicas=1)
        self.ticks(3)
        self.assertEqual(self.ctl.view["web"]["rollout"], "done", "created with the right upstreams")
        paasd.store.x("UPDATE apps SET replicas=2 WHERE name='web'")
        self.ticks(6)
        self.assertEqual(len(self.cloud.upstreams("web")), 2, "replaced with the new list")
        self.assertEqual(self.ctl.view["web"]["rollout"], "done")

    def test_scale_up_and_down_and_host_scale_down(self):
        self.deploy("web", image="nginx:alpine", port=80, replicas=1)
        self.ticks(3)
        app = paasd.store.app("web")
        paasd.set_scale(app, 4)
        paasd.store.x("UPDATE apps SET replicas=4 WHERE name='web'")
        self.ticks(3)
        self.assertEqual(len(self.cloud.replicas("web")), 4)
        self.assertEqual(len(self.cloud.upstreams("web")), 4)
        hosts_at_peak = len(self.cloud.hosts)
        paasd.store.x("UPDATE apps SET replicas=1 WHERE name='web'")
        self.ticks(4)
        self.assertEqual(len(self.cloud.replicas("web")), 1)
        self.assertEqual(len(self.cloud.upstreams("web")), 1)
        self.assertLess(len(self.cloud.hosts), hosts_at_peak, "empty container hosts are deleted")

    def test_rolling_update_keeps_serving(self):
        self.deploy("web", image="app:v1", port=8080, replicas=2)
        self.ticks(3)
        self.deploy("web", image="app:v2")
        for _ in range(12):
            self.ticks()
            self.assertGreaterEqual(len(self.cloud.upstreams("web")), 1, "never without a replica")
        reps = self.cloud.replicas("web")
        self.assertEqual([c["image"] for c in reps], ["app:v2", "app:v2"])
        self.assertEqual(self.ctl.view["web"]["rollout"], "done")

    def test_bad_version_stops_and_old_keeps_running(self):
        self.deploy("web", image="app:v1", port=8080, replicas=2)
        self.ticks(3)
        self.cloud.broken_images.add("app:bad")
        self.deploy("web", image="app:bad")
        self.ticks(25)
        self.assertEqual(self.ctl.view["web"]["rollout"], "failed")
        imgs = [c["image"] for c in self.cloud.replicas("web")]
        self.assertIn("app:v1", imgs, "the old version still serves")
        self.assertGreaterEqual(len(self.cloud.upstreams("web")), 1)
        self.deploy("web", image="app:v1b")            # the rollback deploy
        self.ticks(12)
        self.assertEqual(self.ctl.view["web"]["rollout"], "done")

    def test_laptop_pull(self):
        self.deploy("web", image="app:v1", port=8080, replicas=2)
        self.ticks(3)
        router_host = self.cloud.ctrs["web-rt"]["host"]
        port = paasd.store.app("web")["campus_port"]
        self.cloud.hosts[router_host]["dead"] = True     # the laptop with the router and a replica goes
        self.ticks(10)
        self.assertNotIn(router_host, self.cloud.hosts, "the lost host is deleted")
        self.assertNotEqual(self.cloud.ctrs["web-rt"]["host"], router_host)
        self.assertEqual(len(self.cloud.replicas("web")), 2)
        self.assertEqual(len(self.cloud.upstreams("web")), 2)
        p = [p for p in self.cloud.ports if p["campus_port"] == port]
        self.assertEqual(len(p), 1, "same campus port, same URL")
        self.assertEqual(p[0]["target"], self.cloud.ctrs["web-rt"]["host"])

    def test_spare_host_kept(self):
        paasd.Conf.spare_hosts = 1
        try:
            self.deploy("web", image="app:v1", port=8080, replicas=1)
            self.ticks(4)
            empty = [h for h in self.cloud.hosts if not any(c["host"] == h for c in self.cloud.ctrs.values())]
            self.assertEqual(len(empty), 1, "one empty host kept warm")
            self.ticks(3)
            self.assertEqual(len(self.cloud.hosts), 2, "and only one")
        finally:
            paasd.Conf.spare_hosts = 0

    def test_autoscale(self):
        self.deploy("web", image="app:v1", port=8080, replicas=1)
        self.ticks(3)
        paasd.store.x("UPDATE apps SET min=1, max=4, target_rps=5 WHERE name='web'")
        self.cloud.load["web"] = 300                      # 30 req/s at 10 s per tick
        self.ticks(8)
        self.assertEqual(paasd.store.app("web")["replicas"], 4)
        self.assertEqual(len(self.cloud.replicas("web")), 4)
        self.cloud.load["web"] = 0
        self.ctl.last_change["web"] = 0
        for _ in range(40):
            self.ctl.last_change["web"] = 0               # no waiting for the cooldown in a test
            self.ticks()
        self.assertEqual(paasd.store.app("web")["replicas"], 1)
        self.assertEqual(len(self.cloud.replicas("web")), 1)
        self.assertGreater(paasd.store.app("web")["requests"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
