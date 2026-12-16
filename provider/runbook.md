# Provider runbook

Written for whoever is on duty, including a teammate who didn't build the part. Every command runs
**on the hub host, in the kit folder** unless it says otherwise. Placeholders: `<hub>` is the hub
host, `<laptop-N>` a spoke laptop, `<lab-pc>` the campus address of the hub host.

Log every change in [team-log.md](team-log.md): date, who, command, why.

## Daily checks (2 minutes)

```sh
sudo ./cluster.sh hubctl nodes          # every spoke Ready?
sudo ./cluster.sh cloud status          # api, worker, meter running?
sudo ./cluster.sh edge up               # idempotent: campus ports forwarded
curl -s http://<lab-pc>:<paasd-port>/healthz     # the PaaS loop is alive ("ok": true)
python3 paas/paas.py list                        # every app: rollout done, replicas healthy
```

## 1. Add a laptop (a new spoke host)

1. The laptop passes the homework checklist (Linux, nested KVM `Y`, suspend off, kit unpacked).
2. Give it the next free host ID from [host-plan.md](host-plan.md) and add the row there.
3. Connect its Ethernet to the lab switch. The uplink NIC has **no IP address**.
4. Bring it in (on the new laptop, with the bundle from `sudo ./cluster.sh host export` on the hub host):
   ```sh
   mkdir vdc-cluster && tar xf vdc-host-bundle.tar -C vdc-cluster && cd vdc-cluster
   sudo ./cluster.sh host init <ID> <uplink-nic>
   sudo ./cluster.sh net-up
   sudo ./cluster.sh mtu-check            # 1600-byte frames must reach the hub
   sudo ./cluster.sh spoke add 2          # hv<ID>01, hv<ID>02
   ```
5. Check on the hub host: `sudo ./cluster.sh hubctl nodes` shows `hv<ID>01`, `hv<ID>02` Ready.
6. Test guest: `sudo ./cluster.sh hubctl place --mem 512 --explain` should rank the new nodes.
7. Team log.

## 2. Remove a laptop (planned)

1. See what runs there: `sudo ./cluster.sh hubctl vms | grep hv<ID>`.
2. Container hosts of the PaaS on it: the PaaS moves apps off by itself once a host stops
   answering, but a planned removal is gentler: delete the container host's containers through the
   PaaS (scale the app down and up again), or just stop the laptop and let the PaaS evacuate (see 4).
3. Other tenants' VMs: tell the tenant, or delete and recreate them elsewhere through the API.
4. Evict the spokes: portal → Nodes → evict, or `DELETE /provider/nodes/{name}`.
5. Shut the laptop down, update [host-plan.md](host-plan.md), team log.

## 3. Onboard a tenant (a new customer)

The catalog is code: add the tenant to [catalog.json](catalog.json) (quota `"standard"` unless
agreed otherwise), then:

```sh
export VDC_API=http://<lab-pc>:36100 VDC_PROVIDER_USER=admin VDC_PROVIDER_PASS=...
python3 provider/apply-catalog.py --check     # what will change
python3 provider/apply-catalog.py             # tenant, quota, accounts; password in provider/.secrets/
```

Give the customer, privately: the portal URL `http://<lab-pc>:<portal-port>/`, the admin username
and the password from `provider/.secrets/<admin>`, and [service-catalog.md](service-catalog.md).
They do everything else themselves (VMs, containers, keys, ports). The acceptance test (Phase 5)
is exactly this, with a teammate as the customer and nobody touching their tenant.

## 4. A laptop is lost (pulled, crashed, battery dead)

What happens by itself, within about 1–2 minutes:

| Layer | What notices | What it does |
|---|---|---|
| hub | its spokes miss three polls | `hubctl nodes`: NotReady |
| PaaS | the containers on that container host fail 3 probes in a row, and the container service can't reach the host over SSH | evacuates the host: deletes its containers, then the host (`paas hosts` shows `EVACUATING`); creates replacement replicas on the other hosts; if the router was there, a new router with the **same campus port** |
| SaaS | the router's other replicas keep answering | users see at most a few failed requests |

What the person on duty does:

```sh
sudo ./cluster.sh hubctl nodes                  # which spokes are NotReady -> which laptop
python3 paas/paas.py hosts                       # EVACUATING on the lost container host
python3 paas/paas.py events saas | tail -20      # replacing, router moved, campus port re-pointed
python3 paas/paas.py status saas                 # healthy replicas back to the wanted number
curl -s http://<lab-pc>:<saas-port>/healthz
```

If after 5 minutes it is not back:

1. `paas status saas` shows replicas `creating` for long: the container service is making a new
   host (`GET /addon/containers/jobs`). If the tenant is at `--max-hosts`, delete a broken empty host
   (`paas hosts`, then `DELETE /addon/containers/hosts/<name>` with the PaaS tenant's token).
2. The router does not come back: `paas events saas`, then rerun the IaC, which is idempotent:
   `cd paas/infra && ansible-playbook site.yml`.
3. paas-core itself is down (it sits on the hub host, which is never pulled): `ansible-playbook site.yml`
   recreates and reconfigures it; the database is on its disk.

Afterwards: the laptop comes back → `sudo ./cluster.sh start hv<ID>01` (or it rejoins by itself),
check `hubctl nodes`, team log with the times (noticed, recovered).

## 5. Scale-down procedure for container hosts

Container hosts are VMs of a tenant, billed per hour, so empty ones must go:

1. **Find:** `GET /addon/containers/hosts` (or `paas hosts`): a host whose `containers` and
   `stacks` are empty.
2. **Wait:** it must have been empty for `PAAS_HOST_IDLE` seconds (default 120), so a scale-up
   right after a scale-down reuses it instead of paying for a new VM boot; `PAAS_SPARE_HOSTS` empty
   hosts (default 1) are kept warm on purpose.
3. **Delete:** `DELETE /addon/containers/hosts/<name>`. The container service refuses if anything
   runs there, so this can't remove a host in use.

paasd runs these three steps on every loop for the PaaS tenant (`scale_down_hosts` in
`paas/paasd.py`); its decisions show in `paas events <app>` as `scale-down: ...`. For other tenants
the provider does it by hand with the same calls, or the tenant does it from the portal (Container
hosts → delete). A host whose setup failed (`status: error`) is deleted at once.

## 6. Placement and capacity (role 5)

* Policy: our plug-in [scheduler/paas-spread.sh](scheduler/paas-spread.sh), in mode `active`:
  ```sh
  sudo ./cluster.sh sched install /path/to/final-project/provider/scheduler/paas-spread.sh
  sudo ./cluster.sh sched mode active
  sudo ./cluster.sh hubctl tenant set paas policy paas-spread      # apply-catalog.py does this too
  sudo ./cluster.sh sched log                                      # decisions, with the ranking
  ```
* Container hosts: `python3 vdc_containers.py --api http://127.0.0.1:36100 --max-hosts 6
  --host-flavor medium` (6 hosts x 1 GB = the PaaS tenant's quota minus paas-core).
* When `no Ready node has N MB free`: add a spoke on a laptop with free RAM
  (`sudo ./cluster.sh spoke add 1` there), or lower `--max-hosts`.

## 7. After a reboot of the hub host

```sh
sudo ./cluster.sh up && sudo ./cluster.sh cloud start && sudo ./cluster.sh edge up
nohup python3 ../vdc-containers/vdc_containers.py --max-hosts 6 >logs/containers.log 2>&1 &
python3 ../vdc-portal/portal.py --api http://127.0.0.1:36100 --addon containers=http://127.0.0.1:8091 \
        --meter-config /opt/vdc-meter/metrics.json &
```
See README-remote-autostart.md in the kit for starting all of this by itself.
