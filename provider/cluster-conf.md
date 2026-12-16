# Our changes to cluster.conf

Rule 1: the kit is used as it is; settings go in `cluster.conf`. These are the lines we change on
the hub host (and the per-PC ones on every laptop through `host init`). Nothing else differs from
the kit's defaults.

| Setting | Kit default | Ours | Why |
|---|---|---|---|
| `EDGE_ALLOW` | `0.0.0.0/0` | `<campus range>` | only campus PCs reach the portal, API and campus ports (role 2) |
| `SCHED_MODE` | `shadow` | `active` | our policy really places guests (role 5) |
| `SCHED_DEFAULT` | `spread` | `spread` | other tenants keep the kit's policy; the PaaS tenant gets `paas-spread` per tenant |
| `HUB_SCHEDULABLE` | `yes` | `yes` | the hub host's capacity is pooled too; paas-core goes there on purpose |
| `HOST_ID`, `UPLINK_NIC` | per PC | see [host-plan.md](host-plan.md) | set by `cluster.sh host init <ID> <nic>` on each laptop |

Started next to the kit, with their own options (not in `cluster.conf`):

| Service | Options |
|---|---|
| vdc-containers | `--host-image alpine --host-flavor medium --max-hosts 6 --reserve-mb 256` |
| vdc-portal | `--addon containers=http://127.0.0.1:8091 --meter-config /opt/vdc-meter/metrics.json` |
| vdc_meter.py | `metrics.json` = [meter/metrics.json](meter/metrics.json) |
| scheduler plug-in | [scheduler/paas-spread.sh](scheduler/paas-spread.sh) via `cluster.sh sched install` |
