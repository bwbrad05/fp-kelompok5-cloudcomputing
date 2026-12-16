#!/usr/bin/env python3
"""paas_usage.py - command metrics for vdc_meter.py (vdc-portal): the PaaS and SaaS levels.

vdc_meter.py runs a `command` metric every round and reads one line per value:
TENANT NAME VALUE. This script prints, for the cloud tenant the PaaS runs in:

    app-hours   gauge   healthy replicas of each PaaS app now        -> "app:<name>"  (replica-hours)
    requests    amount  requests at each app's router since the last round -> "app:<name>"
    saas        amount  requests of each SaaS customer since the last round -> "saas:<customer>"

Environment (set in the metric's "command", or for the meter's service):
    PAAS_TENANT       the cloud tenant of the PaaS (e.g. paas)
    PAAS_URL          http://<lab-pc>:<paasd campus port>
    PAAS_READ_TOKEN   paasd's read-only token (paas/infra/.secrets/paas_read_token)
    SAAS_URL          http://<lab-pc>:<saas campus port>     (saas only)
    SAAS_USAGE_TOKEN  the SaaS app's USAGE_TOKEN             (saas only)
    PAAS_METER_STATE  where the last counters are kept (default ./state/paas_usage.json)

Amounts: the counters only grow, so each round prints the difference to the last round; the first
round only records them; a counter that went down (the app's database was reset) counts from zero.
A source that does not answer prints nothing (the meter skips it) and is charged once it answers.
"""
import json
import os
import sys
import urllib.request


def get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def deltas(kind, counters):
    path = os.environ.get("PAAS_METER_STATE", os.path.join("state", "paas_usage.json"))
    try:
        with open(path) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    last = state.get(kind)
    out = {}
    if last is not None:
        for k, v in counters.items():
            before = last.get(k, 0)
            out[k] = v - before if v >= before else v
    state[kind] = counters
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, path)
    return out


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "app-hours"
    tenant = os.environ.get("PAAS_TENANT", "paas")
    if what in ("app-hours", "requests"):
        usage = get(os.environ["PAAS_URL"].rstrip("/") + "/v1/usage", os.environ["PAAS_READ_TOKEN"])
        if what == "app-hours":
            for u in usage:
                print(tenant, f"app:{u['app']}", u["healthy_now"])
        else:
            for k, v in sorted(deltas("requests", {u["app"]: u["requests"] for u in usage}).items()):
                print(tenant, f"app:{k}", v)
    elif what == "saas":
        rows = get(os.environ["SAAS_URL"].rstrip("/") + "/api/usage", os.environ["SAAS_USAGE_TOKEN"])
        for k, v in sorted(deltas("saas", {r["customer"]: r["requests"] for r in rows}).items()):
            print(tenant, f"saas:{k}", v)
    else:
        sys.exit("usage: paas_usage.py app-hours | requests | saas")


if __name__ == "__main__":
    main()
