---
title: "Kelompok 5: a cloud provider on vdc-cluster"
subtitle: "Final project report, Cloud Computing"
---

<!-- Draft. Everything marked TODO needs a number, a screenshot or a teammate's text from the live
     run. No real IP addresses: write <lab-pc>, <hub>, <laptop-N>. Build the PDF with
     `pandoc report/report.md -o report.pdf` (or paste into the report template). Keep it at 15 pages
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
   host 1 <hub> (server02): hub, hv101, hv102, paas-core     host 2 (server03, WireGuard): hv201, hv202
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

TODO after the demo: the same table for the real pull.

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

# 6. Contribution ledger

| Laptop | Spokes | VM-hours hosted | VM-hours its owner's work used | Fair? |
|---|---|---|---|---|
| host 1 `<hub>` | hv101, hv102 | TODO | TODO | |
| host 2 | hv201, hv202 | TODO | TODO | |

Hosted VM-hours: `GET /provider/vms` with each VM's node, times its running hours (`/provider/usage`).
Used VM-hours: the VMs created by each owner's tenant or role (PaaS container hosts count for the
PaaS owners, `acceptance` for role 3). The hub host carries the hub, paas-core and the database, so
it hosts far more than it uses; that is the price of keeping it fixed.

# 7. Trust model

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

# 8. Single points of failure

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

# 9. Individual sections

One page each: role, Part 2 work, what went wrong, what you learned.

## TODO name: role 1, DC operations / PaaS …

## TODO name: role 2, network and access / …

## TODO name: role 3, service catalog / …

## TODO name: role 4, metering and billing / …

## TODO name: role 5, capacity and placement / …

Material that already exists for these pages: the server01 conflict (another group's hub on the same
switch; we moved to server02), the Packer and APT ordering problem, the 441 MB per node capacity
finding, the router 502 incident and its two fixes (`evidence/router-502.md`), the empty meter
report (the queried configuration had no samples), and the CI run that stopped on a failing test.

# Appendix A: the team log

Paste `provider/team-log.md` here as it is.

# Appendix B: evidence index

See `evidence/README.md`.
