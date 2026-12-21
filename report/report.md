---
title: "Kelompok 5: a cloud provider on vdc-cluster"
subtitle: "Final project report, Cloud Computing"
---

<!-- State on 22/12 (before the demo). Still open, each marked TODO below: the real pull's timeline
     (section 5, after the demo), whaleees's full name and own words in
     section 10, and the ledger's final numbers (section 7, refresh after the demo). No real IP
     addresses: write <lab-pc>, <hub>, <host-2>. Build the PDF with
     `powershell -File report/build-pdf.ps1` (pandoc + Edge, no LaTeX). Keep it at 15 pages
     plus appendices. -->

# 1. Architecture

Our cloud has four layers. Each layer is a customer of the one below it and talks to it only
through its API, with a tenant token.

```
 campus browser / hey / GitHub runner
        │ <lab-pc>:<campus port>
 ┌──────▼──────────────────────────────────────────────────────────────────────┐
 │ SaaS   Notes (Flask, 1–2 replicas)   one deployment, many customers (RLS)   │
 │          ▲ paas CLI / PaaS API (deploy token)                               │
 │ PaaS   paasd + PostgreSQL on paas-core (tenant "paas", on the hub's PC)     │
 │        nginx router per app ──▶ replicas on container hosts                 │
 │          ▲ container service API + cloud API (tenant account paasd)         │
 │ CaaS   vdc-containers: container hosts ctr-paas-N = VMs of tenant "paas"    │
 │          ▲ cloud API (tenant token)                                         │
 │ IaaS   vdc-cluster: hub, spokes hv<ID><NN>, cloud API, portal, meter, edge  │
 └──────────────────────────────────────────────────────────────────────────────┘
   host 1 <hub> (server02): hub, hv101, hv102, paas-core
   host 2 <host-2> (server03, WireGuard): hv201, hv202
```

Before the demo: container host `ctr-paas-2` (hv102, host 1) runs the router `saas-rt` and replica
`saas-r4`; `ctr-paas-1` (hv201, host 2) runs the second replica, so losing either PC leaves one
replica serving (`provider/host-plan.md`, `evidence/d1-nodes.txt`).

| Layer | Runs on | Calls | Code |
|---|---|---|---|
| IaaS | hub + spokes on every laptop | — | the kit, unchanged; our settings in `provider/` |
| CaaS | vdc-containers on the hub host | cloud API as the tenant | the kit, unchanged |
| PaaS | paasd on paas-core (a VM of tenant `paas`, pinned to the hub's PC by our scheduler hint) | cloud API (`/tenant/ports`, `/tenant/flavors`) and the container service | `paas/` |
| SaaS | replicas on container hosts behind the app's router | the PaaS API only (`paas deploy`) | `saas/` |

# 2. The five characteristics across the layers

| | IaaS / CaaS (provider) | PaaS | SaaS |
|---|---|---|---|
| On-demand self-service | A customer creates VMs, containers, keys and campus ports in the portal without us; Phase 5 acceptance test with tenant `acceptance`. *Evidence:* `evidence/d2-container-nginx.png`, `evidence/d2-acceptance.md` | `paas deploy` returns when the app runs; no ticket. *Evidence:* `evidence/router-pull-after.txt` | A team signs up and starts writing at once. *Evidence:* shown live in the demo (two browsers, two teams) |
| Broad network access | `/docs`, the portal and guest ports from a campus PC outside the cluster, limited by `EDGE_ALLOW`. *Evidence:* `evidence/d1-docs-from-campus.png`, `evidence/d1-portal-from-campus.png` | one campus URL per app, kept when the router moves. *Evidence:* `evidence/router-502.md` | browser and JSON API (`X-API-Key`) from campus |
| Resource pooling | spokes from every laptop in one pool; the hub places each VM. *Evidence:* `evidence/d1-nodes.txt` | replicas of several apps share container hosts | all customers share one deployment and one database; row-level security keeps their rows apart |
| Rapid elasticity | container hosts are created when replicas don't fit and deleted when empty (scale-down procedure) | autoscale on requests per second at the router. *Evidence:* `evidence/d4-scaling-cycle.png`, `evidence/d4-host-cycle.png` | absorbed the load test without a code change |
| Measured service | VM-hours (kit), container vCPU- and GB-hours, tunnel-hours (`vdc_meter.py`). *Evidence:* `evidence/d2-meter-report.json`, `evidence/d4-usage-*.txt` | replica-hours and requests per app (`paas usage`, metrics `paas-app-hours`, `paas-requests`) | requests per customer (`/api/usage`, metric `saas-requests`) |

# 3. Service catalog and pricing

| Machine type | vCPU | RAM | Disk | Price / hour |
|---|---|---|---|---|
| tiny | 1 | 256 MB | 2 GB | 0.005 |
| small | 1 | 512 MB | 5 GB | 0.010 |
| medium | 2 | 1 GB | 10 GB | 0.020 |
| large | 2 | 2 GB | 20 GB | 0.040 |

Containers: 0.01 per reserved vCPU-hour and 0.004 per reserved GB-hour, on top of the container
host VM. Tunnels: 0.01 per tunnel-hour. Disk: 0.10 per GB-month, also while a VM is stopped. Platform
(shown back to our own PaaS tenant): 0.005 per replica-hour, 0.00001 per app request, 0.00002 per
SaaS customer request. Standard quota: 4 VMs, 4 vCPU, 2 GB RAM, 40 GB disk, 5 campus ports, 2 extra
addresses, 1 floating IP, 2 tunnels.

**Why.** On 8 GB laptops RAM runs out long before CPU: a spoke's RAM is booked, CPU is shared. So
price grows with RAM, and the largest type is the most a spoke can still host next to a container
host. Containers pay a small premium over their host because the service places and restarts them.
The platform prices are deliberately small; they exist so the three levels can be compared on one
invoice. The catalog is code (`provider/catalog.json`, applied by `provider/apply-catalog.py`, a
second run reports no changes).

# 4. Elasticity

**Rule.** paasd reads the router's request counter (nginx `stub_status`) every 10 s. Wanted
replicas = ⌈requests per second / 15⌉, between min and max (1–2 on our lab, set by `deploy.sh`).
It scales up after two samples above the current count, and down by one after six samples below and
60 s since the last change, so a short dip doesn't cause flapping. A replica asks for just over half
of a container host's free memory, so two replicas never share a host; more replicas than hosts
makes the container service create a host (up to `--max-hosts 6`). A host empty for 120 s is deleted.

**Load test.** 40 concurrent clients for 300 s from a campus PC (`evidence/loadtest.sh 300 40`).
The request rate passed the 15 requests per second threshold at about 17:18:45 UTC on 20/12 and
peaked at 21.7; the autoscaler raised the target from one to two replicas at 17:19:12, the second
replica was healthy about 20 s later, and the app returned to one replica at 17:20:42 once the load
stopped.

![Notes scaled from one replica to two and back](../evidence/d4-scaling-cycle.png)

Of 1,580 client requests, 272 failed (82.8 % success). Almost all failures fall in the 20 seconds
after 17:19:32, when paasd *replaced the router* because the kit's container service refused to
reload it (`vdc-host: 3`, `evidence/router-502.md`). That made us change how routers get their
configuration: they now pull it from paasd and reload themselves, so a scale change no longer
replaces the router. After the change, losing a whole host during the pull rehearsal cost no
customer request at all (section 5).

**What limited us.** The first production deploy failed with 3.5 GiB free on server02, because the
scheduler needs 1,024 MB free on *one* node for a new container host and each node had only 441 MB
left: free memory summed over nodes is not usable capacity. We added hv102, removed the test app
and capped staging at 256 MB. The hub (one VM on one PC) and the container hosts' size (`medium`)
bound how far we can scale. A second PC (host 2) added two spokes with 1,465 MB free each, enough
for one more container host per spoke.

# 5. The laptop pull

**Rehearsal, 21/12.** Host 2 (a second lab machine joined through WireGuard, spokes hv201 and
hv202) carried container host `ctr-paas-1` with replica `saas-r10`. Host 1 carried paas-core, the
router `saas-rt` and replica `saas-r4` (on `ctr-paas-2`). We cut host 2 off abruptly (its WireGuard
interface down, the same as pulling its cable) while a campus PC requested `/healthz` every second.
Timeline from `paas events saas` (`evidence/d5-pull-rehearsal.txt`) and the probe
(`evidence/d5-probe.txt`):

| Time (UTC) | After | What we saw |
|---|---|---|
| 10:36:49 | 0 s | host 2 cut off |
| 10:37:04 | 15 s | the router stops sending to the lost replica ("router now sends to 1 replica(s)"); no customer error |
| ~10:37:20 | ~30 s | hub: hv201 and hv202 NotReady |
| 10:37:24 | 35 s | paasd: "container host ctr-paas-1 does not answer (laptop gone?): evacuating it" |
| 10:37:46 | 57 s | lost host out of placement; replacement `saas-r11` created on host 1 (hv101) |
| 10:39:36 | 2 min 47 s | "router now sends to 2 replica(s)": full capacity again |

Every probe request returned 200: the customer saw no downtime, and capacity was back in under
3 minutes (target: 5). The router never moved, so the campus URL never changed.

**The real pull, 22/12.** TODO after the demo: the same table from `~/d5-demo-events.txt` and the
probe output (who pulled which PC, at what time, first and last failed probe if any).

How it is meant to work: three failed probes in a row plus the container service unable to reach
the host over SSH mark a container host as lost. paasd deletes its containers and the host, holds
new placements until the host is out of placement (so nothing lands on the dead host again), then
recreates the replicas and, if needed, the router with the same campus port. With two replicas on
two laptops the survivor keeps answering during all of this; with one replica the SaaS is down
until a replacement starts, which is why we raise `SAAS_MIN_REPLICAS` to 2 for the demo.

What we would change:

- **Stale guests after a return.** When the hub deletes a guest on an unreachable spoke it only
  drops it from its registry (`hubctl vm del`: "unreachable, removing from registry"), and the new
  `ctr-paas-1` got the old one's address. Before reconnecting host 2 we therefore checked hv201
  with `virsh list --all` (no guests left) so that no old copy could answer for that address. A
  real provider fences a returning node: it compares the node's guests with the registry and
  destroys the ones that were moved, before the node may carry traffic again.
- **No rebalancing.** After the recovery both replicas ran on host 1. paasd does not move a
  replica back when host 2 returns, so a second pull of host 1's spokes would have taken the whole
  app. A rebalance step (one replica per PC when a PC is back) would close this.
- **The router is still one container.** It sat on host 1 in the rehearsal; had it been on the
  pulled host, customers would have seen errors until paasd recreated it (same campus port).

# 6. Infrastructure as code and the pipelines

**The PaaS from an empty tenant.** `paas/infra/site.yml` imports four playbooks: `core.yml` (VM
`paas-core` through the cloud API, its campus port, the inventory), `postgres.yml` (the managed
database), `paasd.yml` (the PaaS API and its reconcile loop) and `apps.yml` (the sample app,
deployed through the PaaS API like any customer's). Everything it creates is asked for through an
API with the tenant's token; nothing is done by hand on a node.

**Idempotence (D3).** We ran `site.yml` twice on the lab PC on 21/12 at 17:00 UTC:

| Run | localhost | paas-core | What changed |
|---|---|---|---|
| first (`evidence/d3-site-first.txt`) | ok=15 changed=1 | ok=18 changed=0 | only the sample app `hello`, which did not exist yet |
| second (`evidence/d3-site-second.txt`) | ok=14 changed=0 | ok=18 changed=0 | nothing |

`paasd.yml` alone, rerun after the router change, also reports changed=0
(`evidence/d3-paasd-rerun.txt`).

**What running it taught us.** Three bugs only showed up when the playbooks ran on the lab PC
instead of the runner:

- *The campus address does not hairpin.* `apps.yml` called the PaaS API at its campus URL, which
  is not reachable from the lab PC itself. It now uses the API's direct address when
  `VDC_SSH_DIRECT` is set. The override first had no effect: `core.yml` sets a *fact* `paas_url`,
  and facts win over play variables, so we renamed the playbook's variable to `api_url`.
- *Types through templating.* The app's body was built field by field, so the port arrived as a
  string and paasd answered 422. The body is now one expression with `| int`.
- *A loopback cloud API.* One rerun wrote `VDC_API=http://127.0.0.1:36100` into paasd's
  environment; from paas-core that is paas-core itself, so paasd could not log in and restarted in
  a loop. `paasd.yml` now refuses a loopback address before it writes anything.

**The CLI (`evidence/d3-cli.txt`).** On the app `site.yml` deployed: `paas list`, `status`,
`env GREETING=from-the-cli`, `env`, `logs --tail 5`, `events`, `url`, `delete`. The `env` change is
a new version, so paasd starts a rolling update: it *first* creates a replica of the new version,
and only then stops an old one. There was no free 1,024 MB slot for a new container host at the
time ("no node fits ctr-paas-4"), so after three failed tries paasd stopped the rollout and the old
version kept serving: the failure a customer should get, not an outage.

**Pipelines (D4).** `.github/workflows/saas.yml` runs on a self-hosted runner on the lab PC:
test → build the image → staging (deploy + smoke test) → production (rolling update, with the
previous image noted for a rollback). A commit with a failing test stops before staging
(`evidence/d4-pipeline-stopped.png`); a good commit reaches production
(`evidence/d4-pipeline-ok.png`). `.github/workflows/infra.yml` runs `vdc.py plan` and
`site.yml --check --diff` on pull requests, and on main applies, smoke-tests and checks idempotence
(a second `site.yml` must report changed=0). We found that its steps piped `ansible-playbook` into
`tee` without `pipefail`, so a failed playbook still showed a green step; all steps now run under
`bash -eo pipefail`.

# 7. Contribution ledger

Both machines are lab PCs, not personal laptops, and all of the team's work runs in one tenant,
`paas`, so "its owner's work" cannot be split per machine. What each machine hosted, from
`GET /provider/vms` (placement) and `/provider/usage` (VM-hours, 1/12 to 21/12 17:17 UTC):

| VM (tenant) | VM-hours | Ran on |
|---|---|---|
| paas-core (paas) | 29.8 | hub, host 1 |
| ctr-paas-2 (paas) | 25.8 | hv102, host 1 |
| ctr-paas-1 (paas) | 16.3 | the name was reused: first on host 1 (deleted empty at 06:25 on 21/12), then on hv201, host 2, from 06:40 to the pull at 10:37 (4.0 h), and on hv201 again after we rebalanced |
| ctr-paas-3 (paas) | 0.2 | the D3 sample app, deleted |
| ctr-acceptan-1 (acceptance) | 0.9 | the Phase 5 test customer, deleted |

| Machine | Spokes | In the cluster since | VM-hours hosted | Fair? |
|---|---|---|---|---|
| host 1 `<hub>` | hv101, hv102 | 20/12 | 56 to 68 (55.6 for paas-core and ctr-paas-2, plus the host 1 part of ctr-paas-1) | carries far more than its share, by design |
| host 2 `<host-2>` | hv201, hv202 | 21/12 | at least 4.0, plus ctr-paas-1 since the rebalance | joined late; carries one replica so a pull is survivable |

TODO after the demo: refresh both tables (the meter's last sample was 21/12 17:17 UTC).

The hub host carries the hub, paas-core and the database, so it hosts far more than anyone uses on
it; that is the price of keeping it fixed (section 9). Host 2 adds 2.9 GB of placeable memory (two
spokes with 1,465 MB free each) and is what makes the laptop pull a test of anything.

# 8. Trust model

Every laptop holds the cluster's join token and the lab's SSH key, and root on a laptop sees the
unencrypted Geneve traffic of the guests on its spokes. In practice any team member can join a rogue
spoke, log in to every node, and read or change any tenant's traffic, including our SaaS database
traffic between replicas and paas-core. Tenants are separated from each other, not from the people
who run the hardware.

A real provider: separates hardware operators from tenants, issues a credential per node that can be
revoked (not one shared token), encrypts the overlay (IPsec/WireGuard between nodes), keeps keys in
an HSM or a secret store, measures node boot (TPM attestation) before admitting a node, and logs
every operator action. Our own parts follow the same ideas on a small scale: generated secrets in
`.secrets/` and repository secrets, never in git; a read-only token for the meter; per-router
HMAC tokens; row-level security so the app cannot leak across customers even with a bug.

# 9. Single points of failure

| | What fails | Fix first? |
|---|---|---|
| the hub | scheduling, the cloud API's view of the cluster, tenant routing (the tenant router and NAT run there) | |
| the hub host (server02) | the hub, the cloud API, the portal, the container service, paas-core and the SaaS database | **first** |
| the switch / network path | every spoke on it, and the WireGuard tunnels of remote laptops | |

We would fix the hub host first, because it fails all four layers at once and also holds the only
copy of the data. Steps: move the PaaS database off it to a replicated PostgreSQL (a primary and a
standby on two laptops, or backups shipped off-host every few minutes); run a second hub in standby
with the hub's state (`/var/lib/lab`, `state/cloud/cloud.db`) replicated; put the cloud API and the
container service behind an address that can move (keepalived). The switch comes next: two
switches, or WireGuard over the campus network as a fallback path, which the kit already supports.

# 10. Individual sections

We finished as a team of two. The project's five parts were split by focus: whaleees took part 1
(the provider: IaaS and CaaS) and part 2 (the platform), Bradley took part 4 (elasticity) and
part 5 (the laptop pull), and we built part 3 (the SaaS) together. Each of us also fixed things in
the other's parts when a run on the lab PC found them; the team log (Appendix A) says who did what
and when. The drafts below are built from the commits and the team log; each of us rewrites our
own in our words.

## whaleees (TODO full name): part 1, the provider, and part 2, the platform

*Work.* Brought up the cluster on the hub host (server02) after the server01 conflict (another
group's hub on the same switch): hub, spokes, cloud API, portal, edge. Added hv102 after finding
that each node had only 441 MB free, while a container host needs 1,024 MB on *one* node. Applied
the service catalog (`apply-catalog.py`, second run no changes) and ran the meter
(`evidence/d2-*`); ran the container part of the acceptance test. For the platform: paas-core,
paasd and the pipelines on the self-hosted runner, with one run reaching production and one stopped
by a failing test (`evidence/d4-pipeline-*.png`); capped staging at 256 MB so production fits.
Diagnosed the router 502 incident and its first fix (`evidence/router-502.md`).

*What went wrong.* TODO in your own words. Material: the server01 conflict; the Packer and APT
ordering problem; the first production deploy failing with 3.5 GiB free in total; the router 502
(the kit's container service refused the router reload, `vdc-host: 3`); the empty meter report
(the queried configuration had no samples).

*What I learned.* TODO.

## Bradley Widjaja: part 4, elasticity, and part 5, the laptop pull

*Work.* The first version of the repository (provider settings, PaaS, SaaS, pipelines, evidence
tooling). Elasticity: read the load test (threshold, 1 → 2 → 1 replicas, 82.8 % success) and traced
the failures to the router being replaced on every scale change; changed routers to pull their
configuration from paasd with a per-router token, so scaling no longer touches the router
(`evidence/router-pull-after.txt`). The laptop pull: joined the second lab PC as host 2 over
WireGuard (hv201, hv202), placed one replica on each host, rehearsed the pull with zero failed
requests and full capacity back in 2 min 47 s (`evidence/d5-*`), and wrote the demo script. Also:
the D1 screenshots from a campus PC, the D3 runs and the fixes they needed, `pipefail` in the infra
pipeline, and the VM part of the acceptance test.

*What went wrong.* After the router rollout paasd restarted in a loop: the rerun had written a
loopback cloud API address into its environment, and from paas-core that address is paas-core
itself. Joining host 2 stopped twice on missing packages (`wireguard-tools` on the hub host, `ping`
for `mtu-check` on host 2). After the rehearsal both replicas sat on host 1, because paasd does not
rebalance when a machine returns; we rebalanced by hand.

*What I learned.* Pushing configuration through someone else's API breaks when that API changes
its rules; a pull with a token is simpler and survives. Free memory summed over nodes is not usable
capacity. A failure test only means something if the replicas are really on different machines, so
check placement before pulling. TODO: own words.

## Together: part 3, the SaaS

Notes is one deployment for all customers: a team signs up and gets an API key, PostgreSQL
row-level security keeps each team's rows apart even if the app has a bug, and `/api/usage` meters
requests per customer. It reaches production only through the pipeline (test, image, staging,
production) and runs on the platform like any other customer's app. Shown live in the demo with two
browsers and two teams.

# Appendix A: the team log

From `provider/team-log.md`, as it is. Times are UTC.

| Date | Who | Command | Why |
|---|---|---|---|
| 2026-12-16 | Bradley | first commit of `final-project/` | provider settings, PaaS, SaaS, pipelines, evidence tooling |
| 2026-12-20 | whaleees | moved from server01 to server02 | another group's hub ran on server01, on the same switch |
| 2026-12-20 | whaleees | `cluster.sh host init 1 <nic>`, `init`, `build`, `up` on `<hub>` | hub host, Phase 1 |
| 2026-12-20 | whaleees | `cluster.sh spoke add` (hv102) | each node had only 441 MB free; a container host needs 1,024 MB on one node |
| 2026-12-20 | whaleees | `ansible-playbook site.yml`, `saas/deploy.sh` | the PaaS and Notes in production |
| 2026-12-20 14:27 | whaleees | router reload failed (`vdc-host: 3`); paasd replaces the router | router 502 incident, `evidence/router-502.md` |
| 2026-12-20 17:18 | whaleees | `sh evidence/loadtest.sh 300 40` from a campus PC | D4 elasticity: 1 → 2 → 1 replicas |
| 2026-12-20 | whaleees | staging limited to 256 MB | leave room for production |
| 2026-12-21 | Bradley | `ansible-playbook paasd.yml` (router pull) | routers pull their configuration; no more replacement on scaling |
| 2026-12-21 | Bradley | rerun of `paasd.yml` with the campus cloud API address | paasd restarted in a loop with a loopback `VDC_API`; guard added to `paasd.yml` |
| 2026-12-21 | Bradley | `apt install wireguard-tools` on `<hub>`; `cluster.sh host export <file> --remote 2` | prepare host 2 |
| 2026-12-21 | Bradley | on `<host-2>`: `host init 2 --wg <hub>`, `net-up`, `apt install iputils-ping`, `mtu-check`, `spoke add 2`, `autostart on` | host 2 with hv201 and hv202 |
| 2026-12-21 06:40 | Bradley | `paas autoscale saas --min 2 --max 2` | one replica on each host before the rehearsal |
| 2026-12-21 10:36 | Bradley | host 2's WireGuard interface down | D5 pull rehearsal, `evidence/d5-pull-rehearsal.txt` |
| 2026-12-21 | Bradley | `cluster.sh ssh hv201 virsh list --all`, then `net-up` on `<host-2>` | no stale guest before host 2 returns |
| 2026-12-21 | Bradley | rebalance by hand: one replica back on hv201 | paasd does not rebalance after a return |
| 2026-12-21 16:19 | whaleees | acceptance test, container part, as `accept-admin`: nginx on campus port 47003 | D2, `evidence/d2-acceptance.md` |
| 2026-12-21 17:00 | Bradley | `ansible-playbook site.yml` twice; the CLI session | D3, `evidence/d3-*` |
| 2026-12-21 | Bradley | deleted `accept-nginx`, `ctr-acceptan-1` and its campus port | Phase 5 leftovers held 1 GB on a spoke the demo needs |
| 2026-12-21 17:32 | Bradley | acceptance test, VM part, as `accept-admin`: key, `small` alpine VM, campus port, SSH, billing, cleanup | D2, `evidence/d2-acceptance.md` |
| 2026-12-21 | Bradley | `service-catalog.md`: the memory each image needs | the test's `tiny` + `alpine` was refused (409) |

# Appendix B: evidence index

See `evidence/README.md`.
