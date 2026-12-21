# Service catalog

What our cloud sells, at what price, within which limits. Prices are in credits (the portal shows
the currency symbol you set). The source of truth is [catalog.json](catalog.json) and
[meter/metrics.json](meter/metrics.json); `apply-catalog.py` puts them into the cloud.

## Virtual machines (IaaS)

| Machine type | vCPU | RAM | Disk | Price per hour |
|---|---|---|---|---|
| tiny | 1 | 256 MB | 2 GB | 0.005 |
| small | 1 | 512 MB | 5 GB | 0.010 |
| medium | 2 | 1 GB | 10 GB | 0.020 |
| large | 2 | 2 GB | 20 GB | 0.040 |

Images: `alpine` (user `alpine`, root via `doas`; needs at least 512 MB, so `small` or larger) and
`cirros` (user `cirros`, fits `tiny`), plus whatever `hubctl images` lists. A stopped VM
is not charged for running hours; its disk is (0.10 per GB-month).

## Containers (CaaS)

Run a container from the portal (Containers → Run) or `POST /addon/containers`. It runs on a
container host, a `medium` VM in your own tenant that the service creates and charges like any VM.
On top of that:

| | Price |
|---|---|
| container vCPU reserved | 0.01 per vCPU-hour |
| container memory reserved | 0.004 per GB-hour |
| a campus port (`expose: ports`) | included in the quota |

## Access and extras

| | Price |
|---|---|
| public tunnel (Cloudflare) | 0.01 per tunnel-hour |
| internet access for your VMs | included |

## Standard quota (every new tenant)

| VMs | vCPU | RAM | Disk | Campus ports | Extra addresses | Floating IPs | Tunnels |
|---|---|---|---|---|---|---|---|
| 4 | 4 | 2 GB | 40 GB | 5 | 2 | 1 | 2 |

Container hosts count against the VM quota, at most 6 per tenant. Ask the provider for more.

## Platform (our own PaaS tenant; shown back, not invoiced to outside customers)

| | Price |
|---|---|
| app replica | 0.005 per replica-hour |
| request at an app's router | 0.00001 per request |
| SaaS request, per SaaS customer | 0.00002 per request |

## Why these prices

* VM prices scale with RAM, because RAM is what runs out first on 8 GB laptops (CPU is shared
  well; a spoke's RAM is booked).
* Containers pay a little on top of their host VM because the service does the work of placing
  them and keeping them running.
* Tunnels cost the same as a small VM: they hold a public endpoint open.
* The platform prices are small and exist so the three levels (VM-hours, container-hours, app
  requests) can be compared on one invoice.

## Getting started (customer)

1. The provider creates your tenant and gives you an admin login.
2. Portal `http://<lab-pc>:<portal-port>/`: log in, add your SSH key, create a VM or run a container.
3. Reach it: SSH with the port from *Connect*, a web container on `<lab-pc>:<campus port>`.
4. Billing → Invoices shows what you used this month.
