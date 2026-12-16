#!/usr/bin/env python3
"""End to end, offline: the real paasd HTTP API and the real `paas` CLI (as a subprocess), with the
reconcile loop running against the stand-in cloud of test_paasd.py.

    python3 paas/tests/test_cli.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_paasd import FakeCloud, paasd  # noqa: E402

CLI = os.path.join(os.path.dirname(HERE), "paas.py")


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cloud = FakeCloud()
        paasd.kit = cls.cloud
        paasd.http_get = cls.cloud.http_get
        paasd.Conf.interval = 0.2
        d = tempfile.mkdtemp()
        paasd.store = paasd.Store(os.path.join(d, "paas.db"))
        paasd.Conf.tokens_file = os.path.join(d, "tokens.json")
        with open(paasd.Conf.tokens_file, "w") as f:
            json.dump({"deploy-tok": {"user": "ci", "role": "deploy"}, "read-tok": {"user": "meter", "role": "read"}}, f)
        with open(paasd.Conf.databases_file, "w") as f:
            json.dump({"saas": "postgresql://saas:pw@10.199.20.5:5432/saas"}, f)
        paasd.ctl = paasd.Controller()
        threading.Thread(target=paasd.ctl.run, daemon=True).start()
        cls.srv = paasd.ThreadingHTTPServer(("127.0.0.1", 0), paasd.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def paas(self, *args, token="deploy-tok", ok=True):
        env = dict(os.environ, PAAS_URL=self.url, PAAS_TOKEN=token)
        r = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, env=env, timeout=120)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_1_deploy_and_inspect(self):
        r = self.paas("deploy", "notes", "ghcr.io/team/saas:abc123", "--port", "8080", "--replicas", "2",
                      "--db", "saas", "--health", "/healthz", "--env", "SECRET_KEY=s", "--timeout", "60")
        self.assertIn("runs on 2 replica(s)", r.stdout)
        r = self.paas("status", "notes")
        self.assertIn("2 healthy of 2 wanted", r.stdout)
        self.assertIn("http://lab-pc:", r.stdout)
        reps = self.cloud.replicas("notes")
        self.assertTrue(all(c["env"]["DATABASE_URL"].startswith("postgresql://saas:") for c in reps), "--db injects the URL")
        self.assertIn("notes", self.paas("list").stdout)
        self.assertTrue(self.paas("url", "notes").stdout.strip().startswith("http://lab-pc:"))

    def test_2_env_and_rolling_restart(self):
        r = self.paas("env", "notes", "GREETING=hi")
        self.assertIn("version 2", r.stdout)
        self.assertIn("GREETING=hi", self.paas("env", "notes").stdout)
        self.assertTrue(all(c["env"].get("GREETING") == "hi" for c in self.cloud.replicas("notes")))

    def test_3_same_deploy_changes_nothing(self):
        before = self.paas("status", "notes").stdout
        r = self.paas("deploy", "notes", "ghcr.io/team/saas:abc123", "--port", "8080", "--db", "saas",
                      "--health", "/healthz", "--env", "SECRET_KEY=s", "--env", "GREETING=hi", "--timeout", "60")
        self.assertIn("version 2", r.stdout, "same image and env: no new version")
        self.assertIn("version 2", before)

    def test_4_scale_logs_events_usage(self):
        self.paas("scale", "notes", "3")
        for _ in range(50):
            if len(self.cloud.replicas("notes")) == 3:
                break
            time.sleep(0.1)
        self.assertEqual(len(self.cloud.replicas("notes")), 3)
        self.assertIn("scale by ci", self.paas("events", "notes").stdout)
        self.assertIn("notes", self.paas("usage").stdout)
        self.assertIn("ctr-paas-", self.paas("hosts").stdout)
        self.paas("autoscale", "notes", "--min", "2", "--max", "5", "--rps", "10")

    def test_5_read_token_cannot_change_or_read_env(self):
        r = self.paas("scale", "notes", "1", token="read-tok", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("403", r.stderr)
        self.assertIn("403", self.paas("env", "notes", token="read-tok", ok=False).stderr)
        self.assertIn("notes", self.paas("usage", token="read-tok").stdout)
        self.assertIn("401", self.paas("list", token="wrong", ok=False).stderr)

    def test_6_bad_input(self):
        self.assertIn("422", self.paas("deploy", "Bad_Name", "nginx", ok=False).stderr)
        self.assertIn("422", self.paas("deploy", "web-rt", "nginx", ok=False).stderr)
        self.assertIn("422", self.paas("deploy", "x", "nginx", "--db", "nope", ok=False).stderr)
        self.assertIn("422", self.paas("deploy", "y", "nginx", "--env", "PORT=1", ok=False).stderr)

    def test_7_delete(self):
        self.paas("delete", "notes", "--yes")
        for _ in range(50):
            if not self.cloud.replicas("notes") and "notes-rt" not in self.cloud.ctrs:
                break
            time.sleep(0.1)
        self.assertEqual(self.cloud.replicas("notes"), [])
        self.assertEqual(self.cloud.ports, [], "its campus port is closed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
