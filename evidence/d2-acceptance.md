# D2: acceptance test (Phase 5)

A teammate acts as a new customer of our cloud, using only the portal, the service catalog
(`provider/service-catalog.md`) and the login we gave them. Nobody touches their tenant while
they work. No real addresses here: write `<lab-pc>`. Times are UTC (local time is UTC+7).

| | |
|---|---|
| Date, time | 2026-12-21: container part before 16:19; VM part 17:32 to 17:39 |
| Customer (teammate) | Kresna Winata Perwiro Negoro (container part, steps 6–7); Bradley Widjaja (steps 1–5, 8, 9) |
| Provider on duty | nobody watched live; the provider checked the cluster before and after (`hubctl vms`, `hubctl nodes`) |
| Tenant / login | `acceptance` / `accept-admin` |
| What they were given | portal URL `http://<lab-pc>:8080/`, the login (privately), the service catalog |

## What they did

| # | Step | Worked? | Time | Notes (what was unclear, what they asked) |
|---|---|---|---|---|
| 1 | Logged in to the portal | yes | 17:32 | |
| 2 | Registered their own SSH public key | yes | 17:33 | the key list then showed 2 keys: the container part had already added one |
| 3 | Created a VM (flavor `small`, image `alpine`) | yes, second try | 17:34 | first try `tiny` + `alpine`: "409: image alpine needs 512 MB, flavor tiny has 256". The catalog listed alpine without saying how much memory it needs. Worked with `small` |
| 4 | Opened a campus port to the VM (port 47003, TCP → `accept-vm`:22) | yes | 17:36 | asked whether the port is TCP or UDP (SSH: TCP). Not strictly needed: Access → Connect already gave the VM its own SSH port (46003) |
| 5 | Connected to the VM from their own laptop (`ssh -p <port> alpine@<lab-pc>`) | yes | 17:35 | through the automatic SSH port 46003 (`hostname` → `accept-vm`, up 1 min), then again through the campus port 47003 |
| 6 | Ran nginx through the container service, exposed on a campus port | yes | before 16:19 | container `accept-nginx` (0.5 vCPU, 256 MB) on campus port 47003; the service created container host `ctr-acceptan-1` (medium) in the customer's tenant for it |
| 7 | Opened the nginx page from their laptop's browser | yes | 16:19 | `http://<lab-pc>:47003/`, nginx welcome page; screenshot: `d2-container-nginx.png` |
| 8 | Looked at their usage / invoice | yes | 17:37 | Billing overview: 0.92 VM-hours, 0.02 month to date (all from `ctr-acceptan-1`); forecast 2.48, "1 VM running now at 0.0100/h" (= `small`). Invoice `INV-ACCEPTANCE-202612` open, 0.92 h, 0.02. Screenshots: `d2-billing-overview.png`, `d2-invoices.png` |
| 9 | Deleted the container, the VM and the port | VM part yes; container part no | 17:39 | VM part: the customer deleted port 47003 and `accept-vm`; VM list empty. Container part: left running, deleted by the provider (below) |

## What failed and what we changed

| Problem | Fix (runbook / catalog change) | Retested? |
|---|---|---|
| The customer of the container part did not delete it; its container host kept a 1 GB slot that the demo needs | provider deleted `accept-nginx`, `ctr-acceptan-1` and port 47003 (team log, 21/12); step 9 is now read out to the customer at the end of the test | yes: in the VM part the customer cleaned up themselves |
| `tiny` + `alpine` refused (409): the catalog did not say alpine needs 512 MB | `service-catalog.md` now says alpine needs `small` or larger and `cirros` fits `tiny` | yes: `small` + `alpine` worked |

After the test (provider): `hubctl vms` shows no `acceptance` guests; hv101 and hv202 back to
1,465 MB free.

## Invoice

From the portal (Billing → Invoices), 21/12 17:37:

| Invoice | Period | Status | VM hours | Amount |
|---|---|---|---|---|
| INV-ACCEPTANCE-202612 | December 2026 | open (month running) | 0.92 | 0.02 |
| INV-ACCEPTANCE-202611 | November 2026 | closed | 0 | 0.00 |

Per item, one meter round of 5 minutes (`d2-meter-check.txt`): `accept-nginx` 0.041667 vCPU-hour
(0.000417) and 0.020833 GB-hour (0.000083); disk of `ctr-acceptan-1` 0.001142 GB-month (0.000114).
`accept-vm` ran about 5 minutes at 0.01 per hour; at the time of the screenshot the meter had not
yet sampled it.
