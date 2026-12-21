# Demo script (30 minutes, from a campus PC outside the cluster)

## The day before

- [ ] Every laptop joined: `sudo ./cluster.sh hubctl nodes` all Ready. Without a spoke laptop the
      laptop pull can't be shown (everything now runs on server02).
- [ ] Two SaaS replicas on two different laptops: set the repository variable
      `SAAS_MIN_REPLICAS=2` and rerun the saas workflow, or `paas autoscale saas --min 2 --max 3 --rps 15`.
      Check `paas status saas`: two healthy replicas, different hosts, different laptops
      (`hubctl vms` shows the node of each `ctr-paas-N`).
- [ ] paasd is the pull-router version: `paas events saas` shows "router now sends to …" after a
      scale change and no "replacing" line.
- [ ] Meter running for at least an hour; `vdc_meter.py --report --tenant paas` has numbers.
- [ ] Runner started on the WSL laptop (`~/actions-runner/run.sh`), a one-line change ready on a branch.
- [ ] `hey` and `evidence/loadtest.sh` work from the demo PC; `PAAS_URL`/`PAAS_TOKEN` (read token) exported.
- [ ] A test tenant name and password for the live onboarding ready in `provider/catalog.json`.
- [ ] Rehearse the laptop pull once and write the times into report section 5.

## On the day

| Min | Who | What | Command / page |
|---|---|---|---|
| 0–10 | provider roles | nodes; catalog; create a tenant live; a VM and a container from the portal; meter and invoice | `hubctl nodes`; `apply-catalog.py`; portal; `vdc_meter.py --report` |
| 10–15 | PaaS deploy | deploy a fresh app with the CLI and open it; push the one-line change, watch saas.yml reach production | `paas deploy hello nginxdemos/hello:plain-text --port 80 --replicas 2`; Actions tab; `paas status saas` |
| 15–20 | SaaS | two people, two teams, same URL; each sees only its notes | two browsers |
| 20–25 | router & scaling | start the load test; replicas and hosts go up, then down | `sh evidence/loadtest.sh 180 40` and `watch paas status saas` |
| 20–30 | DC ops | the lecturer pulls a laptop during the load test or the SaaS part; talk through it | `paas hosts`, `paas events saas`, `curl <saas-url>/healthz`; runbook section 4 |

Stopwatch from the unplug to the first good request. Recovery target: under 5 minutes. If it isn't
back in 3 minutes, follow runbook section 4 ("If after 5 minutes it is not back").
