# paas: our platform on our own cloud

An app (a container image, or a git URL built on the runner) becomes running replicas behind one
nginx router with **one campus URL**. The PaaS is a normal customer of our cloud: it runs in the
tenant `paas` with a tenant account, and uses only the cloud API and the container service API.
It never calls `hubctl` or `docker` on a host.

```
 campus  ──▶  <lab-pc>:<campus port>  ──▶  router  <app>-rt  (nginx:alpine, 64 MB)
                (fixed per app)               │  upstream = the healthy replicas, pushed by paasd
                                              ├──▶ <app>-r7   on ctr-paas-1  (laptop 2)
                                              ├──▶ <app>-r8   on ctr-paas-2  (laptop 3)
                                              └──▶ <app>-r9   on ctr-paas-3  (laptop 4)

 paas CLI / pipelines ──▶ paasd on paas-core (hub's laptop) ──▶ cloud API + vdc-containers API
                          + PostgreSQL (the managed database apps get with --db)
```

| File | What |
|---|---|
| `paas.py` | the CLI (stdlib only) |
| `paasd.py` | the PaaS API and its reconcile loop (stdlib only) |
| `infra/` | the IaC: builds the whole PaaS from an empty tenant (`site.yml`, `tenant.yaml`) |
| `tests/` | offline tests against a stand-in cloud: `python3 tests/test_paasd.py`, `python3 tests/test_cli.py` |
| `../.github/workflows/infra.yml` | the infrastructure pipeline |

## Using it

```sh
export PAAS_URL=http://<lab-pc>:<paasd port>   PAAS_TOKEN=<deploy token>
python3 paas.py deploy hello nginxdemos/hello:plain-text --port 80 --replicas 2
python3 paas.py list
python3 paas.py status hello          # replicas, their hosts, the router, the URL
python3 paas.py scale hello 3
python3 paas.py autoscale hello --min 2 --max 4 --rps 15
python3 paas.py env hello GREETING=hi # rolling restart
python3 paas.py logs hello --tail 50
python3 paas.py events hello          # what the platform did and why
python3 paas.py delete hello --yes
python3 paas.py deploy web --git https://github.com/<org>/<repo>#main --registry ghcr.io/<org>   # needs docker
```

`deploy` on an existing app with a new image is a **rolling update**: with two or more replicas,
one old replica goes, one new one comes and must pass its health check, and so on, so the app keeps
answering. With one replica, the new one starts first. A version whose replicas fail three times
is stopped and the old one keeps running; `deploy` then exits 1, which is what the pipeline's
rollback reacts to. Deploying the same image and settings again changes nothing.

## How it does it (paasd's loop, every 10 s)

| Concern | How |
|---|---|
| health | paas-core is in the tenant subnet, so it probes each replica directly at `<host-ip>:<host-port><health path>` and each router at `/__paas/status` (nginx `stub_status`, allowed only from paas-core) |
| router | `nginx:alpine` that pulls its config: every 3 s it fetches `GET /v1/router/<app>/conf` from paasd (HMAC token, md5 of what it has), checks it with `nginx -t` and reloads. No `exec` through the container service, whose helper rejects multi-argument commands (see `evidence/router-502.md`) |
| one URL | the router is published `internal`; paasd opens the campus port itself (`POST /tenant/ports`) and, when the router moves, closes it and opens **the same number** again (`campus_port` in the request) |
| spreading | a replica asks for just over half of a container host's free memory, so the container service's bin-packing can never put two on one host; the hosts are VMs placed by our scheduler policy `paas-spread`, which puts a tenant's guests on different laptops |
| autoscale | requests per second = the router's request counter difference / time. Wanted replicas = ceil(rps / target), within min-max. Up after 2 samples above, down by one after 6 below and 60 s since the last change |
| hosts follow | more replicas than hosts → the container service creates hosts by itself (up to `--max-hosts`); hosts empty for 120 s are deleted (scale-down procedure, runbook 5); one spare host is kept warm |
| lost laptop | all containers on a host fail 3 probes **and** the container service can't reach the host (`?state=true` → `unknown`): the host is evacuated (its containers, then the host, deleted), new placements wait until it is out of placement, then replacements and, if needed, the router come back elsewhere |
| metering | requests per app (router counter), replica-seconds per app; `GET /v1/usage` for `provider/meter/paas_usage.py` |
| state | SQLite on paas-core (`/var/lib/paasd/paas.db`): the desired state of each app, events, samples. What runs is read from the container service every loop |

## The API

Bearer token: `deploy` tokens change things, `read` tokens (the meter) only read.

| Call | |
|---|---|
| `GET /healthz` | the loop is alive (no token) |
| `GET /v1/apps` · `GET /v1/apps/{app}` | apps with replicas, hosts, rollout, URL |
| `PUT /v1/apps/{app}` | deploy: `image`, `port`, `env`, `replicas`, `db`, `health`, `cpus`, `mem_mb` |
| `POST /v1/apps/{app}/scale` `{"replicas": n}` | fixed size (autoscale off) |
| `POST /v1/apps/{app}/autoscale` `{"min", "max", "target_rps"}` | |
| `GET/PATCH /v1/apps/{app}/env` `{"set": {}, "unset": []}` | |
| `GET /v1/apps/{app}/logs?tail=100&router=1` · `/events` · `/samples?since=600` | |
| `DELETE /v1/apps/{app}` | routers, replicas and campus port |
| `GET /v1/usage` · `/v1/hosts` · `/v1/databases` · `/v1/status` | |

## Building it from an empty tenant (D3)

Prerequisites: the provider onboarded tenant `paas` (`provider/apply-catalog.py`), installed and
activated `paas-spread`, and runs vdc-containers with `--max-hosts 6`. On the runner (or any campus
Linux PC with Ansible):

```sh
cd paas/infra
ansible-galaxy collection install -r requirements.yml
export VDC_API=http://<lab-pc>:36100 VDC_USER=paas-ci VDC_PASS=... PAASD_USER=paasd PAASD_PASS=...
export PAAS_CORE_HOST=1                       # the hub's host ID
python3 ../../tools/iac-lab/vdc.py apply -f tenant.yaml -y
ansible-playbook site.yml                     # paas-core, PostgreSQL, paasd, the sample app
ansible-playbook site.yml                     # again: changed=0
ansible-playbook core.yml smoke.yml           # the PaaS and the sample app answer
cat .secrets/paas_deploy_token                # PAAS_TOKEN for the CLI
```

Copy `.secrets/*` into the repository's secrets once (see `.github/workflows/infra.yml`): from then
on the pipeline writes them back before every run, so tokens and database passwords stay the same.
