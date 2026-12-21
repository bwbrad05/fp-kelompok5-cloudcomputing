# Host-ID and address plan

No real addresses here: the campus side is written `<lab-pc>`, `<laptop-N>`. Underlay addresses
follow from the host ID (the kit's rule) and are private to the lab switch.

| Laptop | Owner | Role | Host ID | Uplink NIC | Spokes | Underlay | RAM / free disk |
|---|---|---|---|---|---|---|---|
| `<hub>` (lab server02) | _(role 1)_ | hub host, never pulled; paas-core runs here | 1 | none (single PC + WireGuard for remote PCs) | hv101, hv102 | 10.20.1.1, hub 10.20.0.2 | |
| `<host-2>` (lab server03) | | spoke host, joined through WireGuard (`host init 2 --wg <hub>`), 2026-12-21 | 2 | WireGuard | hv201 (hv202 if added) | 10.20.2.1 | 7.7 GiB / 84 GB |
| `<laptop-3>` | | spoke host | 3 | | hv301, hv302 | 10.20.3.1 | |
| `<laptop-4>` | | spoke host | 4 | | hv401, hv402 | 10.20.4.1 | |
| `<laptop-5>` | | spoke host | 5 | | hv501, hv502 | 10.20.5.1 | |

Spoke `hv<ID><NN>` has underlay address `10.20.<ID>.(100+NN)`. `SPOKE_MEM=2048` per spoke, so a
laptop with 8 GB runs two spokes and keeps about 4 GB for itself.

Tenants (from `apply-catalog.py`; VNI and subnet picked by the API from its pool):

| Tenant | Who | Subnet |
|---|---|---|
| paas | our PaaS (Part 2) | 10.\<vni>.20.0/24 |
| acceptance | the Phase 5 test customer | 10.\<vni>.20.0/24 |

Fill the owner and NIC columns at the start of Phase 1 and keep this file current (runbook 1 and 2).
