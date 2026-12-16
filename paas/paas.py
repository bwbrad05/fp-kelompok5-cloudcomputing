#!/usr/bin/env python3
"""paas - the command line of our PaaS (Python 3.8+, standard library only).

    export PAAS_URL=http://<lab-pc>:<paasd campus port>  PAAS_TOKEN=<deploy token>

    paas list                                         every app: version, replicas, URL
    paas deploy APP IMAGE [--port 8080] [--env K=V]... [--replicas N] [--db NAME] [--health /healthz]
    paas deploy APP --git URL[#REF] --registry ghcr.io/ORG   build the image here (docker), push, deploy
    paas status APP                                   replicas, hosts, router, rollout
    paas scale APP N                                  N replicas (switches autoscale off)
    paas autoscale APP --min 2 --max 6 --rps 20       N = requests per second / rps, between min and max
    paas env APP                                      show the variables
    paas env APP KEY=VALUE ... [--unset KEY]          change them (rolling restart)
    paas logs APP [--tail 100] [--router]
    paas events APP                                   what the platform did, and why
    paas samples APP [--since 600] [--csv]            request rate, replicas, hosts over time
    paas delete APP [--yes]
    paas usage                                        requests and replica-hours per app
    paas hosts                                        the container hosts under the platform
    paas url APP

deploy waits until the new version runs on every replica (rolling update) and exits 1 if the
rollout fails, so a pipeline can stop on it (--no-wait to return at once).
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request


class Err(Exception):
    pass


def call(method, path, body=None, text=False):
    base = os.environ.get("PAAS_URL", "").rstrip("/")
    tok = os.environ.get("PAAS_TOKEN", "")
    if not base or not tok:
        raise Err("set PAAS_URL (http://<lab-pc>:<port>) and PAAS_TOKEN")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read().decode()
            return raw if text else (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            raw = json.loads(raw).get("detail", raw)
        except (ValueError, AttributeError):
            pass
        raise Err(f"{e.code}: {raw}")
    except urllib.error.URLError as e:
        raise Err(f"paasd at {base} does not answer: {e.reason}")


def kv(items):
    out = {}
    for it in items or []:
        if "=" not in it:
            raise Err(f"{it}: KEY=VALUE")
        k, v = it.split("=", 1)
        out[k] = v
    return out


def show(a):
    auto = a["autoscale"]
    print(f"app       {a['name']}  (version {a['version']}, rollout {a['rollout']})")
    print(f"image     {a['image']}  port {a['port']}  health {a['health']}" + (f"  db {a['db']}" if a['db'] else ""))
    print(f"url       {a['url'] or '(not yet: the router is starting)'}")
    print(f"replicas  {a['healthy']} healthy of {a['replicas']} wanted; {a['mem_mb']} MB, {a['cpus']} vCPU each")
    print(f"autoscale " + (f"{auto['min']}-{auto['max']} replicas at {auto['target_rps']} req/s each"
                           if auto["target_rps"] else "off") + (f"; now {a['rps']} req/s" if a.get("rps") is not None else ""))
    r = a.get("router") or {}
    print(f"router    {r.get('name')} on {r.get('host') or '-'} ({'ok' if r.get('ok') else 'not answering'})")
    for i in a.get("instances", []):
        print(f"  {i['name']:24} v{i['version']:<3} {i['status']:9} {'healthy' if i['healthy'] else '-':8} {i['host'] or '-'}")
    if a.get("env_keys"):
        print(f"env       {', '.join(a['env_keys'])}")


def wait_rollout(app, version, timeout):
    end, last = time.time() + timeout, None
    while True:
        a = call("GET", f"/v1/apps/{app}")
        line = f"rollout {a['rollout']}: {a['healthy']}/{a['replicas']} healthy, " + \
               ", ".join(f"{i['name']} v{i['version']} {'ok' if i['healthy'] else i['status']}" for i in a["instances"])
        if line != last:
            print(time.strftime("%H:%M:%S"), line, flush=True)
            last = line
        if a["version"] != version:
            raise Err(f"another deploy (version {a['version']}) replaced this one")
        if a["rollout"] == "failed":
            for e in call("GET", f"/v1/apps/{app}/events?n=8"):
                print("   ", e["ts"], e["msg"])
            raise Err(f"version {version} failed: the previous version keeps running")
        if (a["rollout"] == "done" and a["healthy"] >= a["replicas"]
                and all(i["version"] == version for i in a["instances"]) and (a["url"] or a["replicas"] == 0)):
            print(f"{app} version {version} runs on {a['healthy']} replica(s): {a['url']}")
            return
        if time.time() > end:
            raise Err(f"rollout not done after {timeout} s (paas status {app}, paas events {app})")
        time.sleep(5)


def build_git(app, git, registry, tag):
    """docker build straight from a git URL, push to the registry, return the image name"""
    if not registry:
        raise Err("--git needs --registry (e.g. ghcr.io/<org>) or PAAS_REGISTRY")
    if not tag:
        url, _, ref = git.partition("#")
        out = subprocess.run(["git", "ls-remote", url, ref or "HEAD"], capture_output=True, text=True)
        tag = (out.stdout.split() or ["latest"])[0][:12]
    image = f"{registry.rstrip('/')}/{app}:{tag}"
    print(f"building {image} from {git}", flush=True)
    for cmd in (["docker", "build", "-t", image, git], ["docker", "push", image]):
        if subprocess.run(cmd).returncode != 0:
            raise Err(f"{' '.join(cmd[:2])} failed")
    return image


def main():
    p = argparse.ArgumentParser(prog="paas", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("list")
    d = s.add_parser("deploy")
    d.add_argument("app")
    d.add_argument("image", nargs="?")
    d.add_argument("--git")
    d.add_argument("--registry", default=os.environ.get("PAAS_REGISTRY"))
    d.add_argument("--tag")
    d.add_argument("--port", type=int)
    d.add_argument("--env", action="append", metavar="KEY=VALUE", help="replaces all variables when given")
    d.add_argument("--replicas", type=int)
    d.add_argument("--db")
    d.add_argument("--health")
    d.add_argument("--mem", type=int, dest="mem_mb")
    d.add_argument("--cpus", type=float)
    d.add_argument("--no-wait", action="store_true")
    d.add_argument("--timeout", type=int, default=900)
    for n in ("status", "url", "events", "delete"):
        x = s.add_parser(n)
        x.add_argument("app")
        if n == "delete":
            x.add_argument("--yes", action="store_true")
    x = s.add_parser("scale")
    x.add_argument("app")
    x.add_argument("replicas", type=int)
    x.add_argument("--keep-autoscale", action="store_true")
    x = s.add_parser("autoscale")
    x.add_argument("app")
    x.add_argument("--min", type=int, required=True)
    x.add_argument("--max", type=int, required=True)
    x.add_argument("--rps", type=float, required=True, help="requests per second per replica (0 = off)")
    x = s.add_parser("env")
    x.add_argument("app")
    x.add_argument("pairs", nargs="*", metavar="KEY=VALUE")
    x.add_argument("--unset", action="append", default=[])
    x.add_argument("--no-wait", action="store_true")
    x = s.add_parser("logs")
    x.add_argument("app")
    x.add_argument("--tail", type=int, default=100)
    x.add_argument("--router", action="store_true")
    x = s.add_parser("samples")
    x.add_argument("app")
    x.add_argument("--since", type=int, default=600)
    x.add_argument("--csv", action="store_true")
    s.add_parser("usage")
    s.add_parser("hosts")
    a = p.parse_args()

    try:
        if a.cmd == "list":
            apps = call("GET", "/v1/apps")
            print(f"{'APP':20} {'VER':>3} {'REPLICAS':>8} {'ROLLOUT':12} {'REQ/S':>6}  URL / IMAGE")
            for x in apps:
                rps = "-" if x.get("rps") is None else f"{x['rps']:.1f}"
                print(f"{x['name']:20} {x['version']:>3} {str(x['healthy']) + '/' + str(x['replicas']):>8} "
                      f"{x['rollout']:12} {rps:>6}  {x['url'] or '-'}  {x['image']}")
        elif a.cmd == "deploy":
            image = a.image
            if a.git:
                image = build_git(a.app, a.git, a.registry, a.tag)
            body = {k: v for k, v in dict(image=image, port=a.port, replicas=a.replicas, db=a.db, health=a.health,
                                          mem_mb=a.mem_mb, cpus=a.cpus).items() if v is not None}
            if a.env is not None:
                body["env"] = kv(a.env)
            if "image" not in body and not body:
                raise Err("deploy APP IMAGE, or deploy APP --git URL --registry REG")
            r = call("PUT", f"/v1/apps/{a.app}", body)
            print(f"{a.app}: version {r['version']} ({r['image']}), {r['replicas']} replica(s)")
            if not a.no_wait:
                wait_rollout(a.app, r["version"], a.timeout)
        elif a.cmd == "status":
            show(call("GET", f"/v1/apps/{a.app}"))
        elif a.cmd == "url":
            print(call("GET", f"/v1/apps/{a.app}")["url"] or "")
        elif a.cmd == "scale":
            r = call("POST", f"/v1/apps/{a.app}/scale", {"replicas": a.replicas, "keep_autoscale": a.keep_autoscale})
            print(f"{a.app}: {r['replicas']} replica(s) wanted, {r['healthy']} healthy now")
        elif a.cmd == "autoscale":
            r = call("POST", f"/v1/apps/{a.app}/autoscale", {"min": a.min, "max": a.max, "target_rps": a.rps})
            print(f"{a.app}: {a.min}-{a.max} replicas, {a.rps} req/s per replica" if a.rps else f"{a.app}: autoscale off")
        elif a.cmd == "env":
            if not a.pairs and not a.unset:
                for k, v in sorted(call("GET", f"/v1/apps/{a.app}/env").items()):
                    print(f"{k}={v}")
            else:
                r = call("PATCH", f"/v1/apps/{a.app}/env", {"set": kv(a.pairs), "unset": a.unset})
                print(f"{a.app}: version {r['version']}, rolling restart")
                if not a.no_wait:
                    wait_rollout(a.app, r["version"], 900)
        elif a.cmd == "logs":
            sys.stdout.write(call("GET", f"/v1/apps/{a.app}/logs?tail={a.tail}" + ("&router=1" if a.router else ""), text=True))
        elif a.cmd == "events":
            for e in call("GET", f"/v1/apps/{a.app}/events?n=100"):
                print(e["ts"], f"[{e['app']}]", e["msg"])
        elif a.cmd == "samples":
            rows = call("GET", f"/v1/apps/{a.app}/samples?since={a.since}")
            if a.csv:
                print("time,rps,replicas_wanted,replicas_healthy,container_hosts")
                for r in rows:
                    print(f"{time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(r['ts']))},{max(r['rps'], 0)},"
                          f"{r['desired']},{r['healthy']},{r['hosts']}")
            else:
                for r in rows:
                    print(time.strftime("%H:%M:%S", time.localtime(r["ts"])),
                          f"{'-' if r['rps'] < 0 else r['rps']:>8} req/s  wanted {r['desired']}  healthy {r['healthy']}  hosts {r['hosts']}")
        elif a.cmd == "delete":
            if not a.yes and input(f"delete {a.app} and all its replicas? (yes/no) ").strip() != "yes":
                print("nothing done")
                return
            call("DELETE", f"/v1/apps/{a.app}")
            print(f"{a.app}: deleting")
        elif a.cmd == "usage":
            print(f"{'APP':20} {'REQUESTS':>10} {'REPLICA-HOURS':>14} {'NOW':>4}")
            for u in call("GET", "/v1/usage"):
                print(f"{u['app']:20} {u['requests']:>10} {u['replica_hours']:>14} {u['healthy_now']:>4}")
        elif a.cmd == "hosts":
            for h in call("GET", "/v1/hosts"):
                print(f"{h['name']:16} {h['status']:10} {h['ip'] or '-':15} {h['free_mb']:>5} MB free  "
                      f"{', '.join(h['containers']) or '(empty)'}" + ("  EVACUATING" if h["evacuating"] else ""))
    except Err as e:
        sys.exit(f"paas: {e}")


if __name__ == "__main__":
    main()
