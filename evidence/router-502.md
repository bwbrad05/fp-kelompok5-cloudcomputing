# HTTP 502 on the hello campus URL

On 20 December 2026 the PaaS reported one healthy replica and a completed rollout.
At 11:41:04 UTC the browser reached the nginx router but received HTTP 502.
The replica returned HTTP 200 to the controller every ten seconds during the failure.

## Reproduction on the team deployment

From the team repository with the CLI environment configured, run:

```sh
python3 paas/paas.py deploy hello nginxdemos/hello:plain-text --port 80 --replicas 1 --timeout 900
python3 paas/paas.py url hello
```

Open the printed URL from a campus client. On the deployment machine inspect:

```sh
python3 paas/paas.py logs hello --router --tail 50
python3 paas/paas.py events hello
python3 paas/paas.py status hello
```

Relevant excerpts from the original terminal output, with network addresses omitted:

```text
11:40:32 rollout done: 1/1 healthy, hello-r1 v1 ok
2026-12-20T11:40:30Z [hello] router reload failed: vdc-host: 3
2026-12-20T11:40:40Z [hello] router reload failed: vdc-host: 3
hello-rt ... no live upstreams while connecting to upstream
hello-r1 ... "GET / HTTP/1.1" 200 141 "-" "paasd-probe" "-"
```

## Cause and proposed correction for the kit maintainer

The router started before its replica was healthy. It needed an updated upstream
list. The container API passes five arguments to the host helper for
`exec hello-rt sh -c <command>`. In [vdc-host](../kit/vdc-containers/host/vdc-host#L24),
`need $# 3 "exec NAME CMD..."` passes the actual count, minimum and usage string.
Inside the function, `$#` is always three. The check compares 3 against 5 and
prints the second argument, 3. Docker never receives the reload command.

Proposed replacement for the maintainer to review:

```sh
need() { [ "$1" -ge "$2" ] || die "$3"; }
```

The supplied copy is unchanged. Existing hosts run an installed helper, so a
source change alone would not update them. The team PaaS workaround waits for
healthy endpoints and replaces the router on this specific rejection. Replacement
can briefly interrupt requests. Live recovery and rolling-update continuity
remain unverified. Attach the relevant redacted server logs when reporting this
to the lecturer. The excerpts above are from the CLI only.

## Follow-up: routers pull their configuration (no exec)

The replacement workaround restarted the router on every change of the upstream list (scale up,
scale down, rolling update, a lost host). Each restart dropped requests and could move the campus
port. paasd now creates routers that fetch their own configuration instead:

- the router container runs nginx as PID 1 and a small loop that asks paasd every 3 seconds for
  `GET /v1/router/<app>/conf?t=<token>&have=<md5>` over the tenant subnet;
- on a change it writes the file, runs `nginx -t` and `nginx -s reload`, and keeps the old file if
  the test fails;
- the token is an HMAC of the app name with a key kept next to paasd's database, so a router can
  only read its own app's configuration;
- paasd knows the router has the new list when the reported md5 matches, and only then reports
  "router now sends to N replica(s)" and the rollout as done.

No call goes through `exec`, so the vdc-host argument check no longer matters, and the kit stays
unchanged. A router made by the earlier paasd is replaced once, keeping its campus port. If a
router cannot reach paasd, paasd falls back to replacing it, as before.

Offline tests: `test_router_pulls_config_without_exec`, `test_old_router_replaced_once_and_keeps_url`
and `test_router_that_cannot_reach_paasd_is_replaced` in `paas/tests/test_paasd.py`. To check it on
the cluster, scale an app from 1 to 2 replicas: `paas events <app>` must show
`router now sends to 2 replica(s)` with no `replacing` line, and the router container keeps its name
and host in `paas status <app>`.
