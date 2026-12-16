#!/usr/bin/env python3
"""apply-catalog.py - the provider's service catalog as code (role 3), through the cloud API only.

    export VDC_API=http://<lab-pc>:36100 VDC_PROVIDER_USER=admin VDC_PROVIDER_PASS=...
    python3 provider/apply-catalog.py --check      what would change, nothing is touched
    python3 provider/apply-catalog.py              make the cloud match catalog.json

It sets the flavors and their prices, onboards the tenants of catalog.json with their quota and
placement policy, and creates their extra accounts. Passwords of new accounts are generated once
and kept in provider/.secrets/<user> (not in git); a second run changes nothing.
"""
import argparse
import json
import os
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


class Api:
    def __init__(self, base, user, pw):
        self.base = base.rstrip("/")
        data = urllib.parse.urlencode({"username": user, "password": pw}).encode()
        self.tok = self.req("POST", "/auth/token", data, {"Content-Type": "application/x-www-form-urlencoded"})["access_token"]

    def req(self, method, path, data=None, headers=None):
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                body = resp.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            sys.exit(f"{method} {path}: {e.code} {e.read().decode(errors='replace')}")

    def __call__(self, method, path, body=None):
        h = {"Authorization": "Bearer " + self.tok}
        data = None
        if body is not None:
            data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
        return self.req(method, path, data, h)


def password(user):
    d = os.path.join(HERE, ".secrets")
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, user)
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_urlsafe(18))
        os.chmod(p, 0o600)
    with open(p) as f:
        return f.read().strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="show what would change")
    ap.add_argument("-f", "--file", default=os.path.join(HERE, "catalog.json"))
    a = ap.parse_args()
    cat = json.load(open(a.file))
    api = Api(os.environ["VDC_API"], os.environ["VDC_PROVIDER_USER"], os.environ["VDC_PROVIDER_PASS"])
    changes = []

    def do(what, method, path, body=None):
        changes.append(what)
        print(("would " if a.check else "") + what)
        if not a.check:
            api(method, path, body)

    have = {f["name"]: f for f in api("GET", "/provider/flavors")}
    for f in cat["flavors"]:
        h = have.get(f["name"])
        if not h or any(h.get(k) != v for k, v in f.items()):
            do(f"flavor {f['name']}: {f['vcpus']} vCPU, {f['mem_mb']} MB, {f['disk_gb']} GB, {f['price_per_hour']}/h",
               "PUT", f"/provider/flavors/{f['name']}", f)

    tenants = {t["name"]: t for t in api("GET", "/provider/tenants")}
    users = {u["username"]: u for u in api("GET", "/provider/users")}
    for t in cat["tenants"]:
        quota = cat["standard_quota"] if t["quota"] == "standard" else t["quota"]
        if t["name"] not in tenants:
            do(f"onboard tenant {t['name']} (admin {t['admin_username']})", "POST", "/provider/tenants",
               {"name": t["name"], "display_name": t["display_name"], "admin_username": t["admin_username"],
                "admin_password": password(t["admin_username"]), "internet": t["internet"], "quota": quota})
        else:
            cur = tenants[t["name"]].get("quota") or {}
            if any(cur.get(k) != v for k, v in quota.items()):
                do(f"quota of {t['name']}: {quota}", "PUT", f"/provider/tenants/{t['name']}/quota", quota)
        if t.get("placement_policy"):
            current = (api("GET", "/provider/placement").get("tenants") or {}).get(t["name"])
            if current != t["placement_policy"]:
                do(f"placement policy of {t['name']}: {t['placement_policy']}", "PUT",
                   f"/provider/tenants/{t['name']}/placement", {"policy": t["placement_policy"]})
        for u in t["users"]:
            if u not in users:
                do(f"account {u} in {t['name']}", "POST", "/provider/users",
                   {"username": u, "password": password(u), "role": "consumer", "tenant": t["name"]})
    print(f"{len(changes)} change(s)" + (" (nothing done: --check)" if a.check and changes else "")
          if changes else "no changes: the cloud matches the catalog")


if __name__ == "__main__":
    main()
