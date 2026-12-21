# Team log

One line per change to the cluster: date, who, command, why. No real IP addresses.
Newest at the bottom. Times are UTC. This goes into the report's appendix as it is.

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
