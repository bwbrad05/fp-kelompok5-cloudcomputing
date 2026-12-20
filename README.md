# Final project: a cloud provider on vdc-cluster

The four supplied tools are under [kit/](kit/), copied unchanged from cloud2023
at commit `5c4bb7383d82cf3d97463972e0c37b7213884d95`. For a new installation,
start in `kit/vdc-cluster`. Existing servers should keep using their original kit
directory because it holds the running VM disks, keys and service state.
The workflows still use `tools/iac-lab`. See the [router incident report](evidence/router-502.md).

```
SaaS   saas/        Notes: multi-tenant, row-level security, usage per customer
         │ paas CLI / PaaS API
PaaS   paas/        paasd (deploy, router, rolling updates, autoscale, lost-host recovery, metering)
         │ container service API + cloud API, tenant token of tenant "paas"
CaaS   vdc-containers (kit)       container hosts = VMs of the tenant
         │ cloud API, tenant token
IaaS   vdc-cluster (kit) + provider/   catalog, prices, quotas, meter, scheduler policy, runbook
```

| Folder | What | Owner |
|---|---|---|
| `provider/` | `cluster.conf` changes, service catalog (as code: `catalog.json` + `apply-catalog.py`), meter config and PaaS/SaaS metrics, scheduler policy `paas-spread`, runbook, host plan, team log | roles 1–5 |
| `paas/` | the PaaS: `paasd.py`, `paas.py`, its IaC (`infra/`), tests | PaaS deploy (2), router & scaling (1) |
| `saas/` | the app, its tests, `deploy.sh`, `smoke.sh` | SaaS (1) |
| `.github/workflows/` | `infra.yml` (PaaS IaC pipeline), `saas.yml` (application pipeline) | PaaS deploy |
| `tools/iac-lab/` | unmodified copies of `vdc.py`, `vdc_api.py`, `inventory.py` for the runner | |
| `evidence/` | outputs, screenshots, load test and its graph | everyone |

## Order of work

| Phase | Do | Read |
|---|---|---|
| 1 | hub + every laptop joined; fill [provider/host-plan.md](provider/host-plan.md) | kit README, multi-PC section |
| 2 | cloud API, portal, `edge up`, `EDGE_ALLOW`; D1 from a campus PC | [provider/cluster-conf.md](provider/cluster-conf.md) |
| 3 | `apply-catalog.py`; vdc-containers + portal addon | [provider/service-catalog.md](provider/service-catalog.md) |
| 4 | meter with [provider/meter/metrics.json](provider/meter/metrics.json); `sched install paas-spread.sh`, mode active | [provider/runbook.md](provider/runbook.md) |
| 5 | acceptance test with tenant `acceptance` | runbook 3 |
| 6 | runner (`paas/infra/setup-runner.sh`), `site.yml` → D3 | [paas/README.md](paas/README.md) |
| 7 | SaaS through `saas.yml`; `evidence/loadtest.sh` → D4 | [saas/README.md](saas/README.md), [evidence/README.md](evidence/README.md) |
| 8 | demo; the laptop pull | runbook 4 |

## Checks that run without the cluster

```sh
python3 paas/tests/test_paasd.py      # the reconcile loop: spread, rolling update, bad version, laptop pull, autoscale, hosts
python3 paas/tests/test_cli.py        # the PaaS API + CLI end to end
sh kit/vdc-cluster/scheduler/test-plugin.sh provider/scheduler/paas-spread.sh
cd saas && TEST_DATABASE_URL=... pytest -q && ruff check app tests
```

## The five characteristics, and where each layer shows it

| | IaaS/CaaS (provider) | PaaS | SaaS |
|---|---|---|---|
| On-demand self-service | portal / API: VMs, containers, keys, ports without us | `paas deploy` / API, no ticket | sign-up creates a team at once |
| Broad network access | `/docs`, portal and campus ports from any campus PC (`EDGE_ALLOW`) | one campus URL per app, fixed across moves | browser + JSON API from campus |
| Resource pooling | five laptops' spokes, one scheduler; tenants share nodes | replicas of many apps share container hosts | all customers share one deployment and database, kept apart by RLS |
| Rapid elasticity | spokes added/removed; container hosts created and deleted with demand | autoscale on requests/s; hosts follow and are scaled down | absorbs a load test without changes |
| Measured service | VM-hours (kit), container vCPU/GB-hours, tunnels (`vdc_meter.py`) | replica-hours and requests per app | requests per customer |
