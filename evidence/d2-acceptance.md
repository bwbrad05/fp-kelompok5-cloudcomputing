# D2: acceptance test (Phase 5)

A teammate acts as a new customer of our cloud, using only the portal, the service catalog
(`provider/service-catalog.md`) and the login we gave them. Nobody touches their tenant while
they work. No real addresses here: write `<lab-pc>`.

| | |
|---|---|
| Date, time | 2026-12-21, __:__ to __:__ |
| Customer (teammate) | _(name)_ |
| Provider on duty | _(name)_ |
| Tenant / login | `acceptance` / `accept-admin` |
| What they were given | portal URL `http://<lab-pc>:8080/`, the login (privately), the service catalog |

## What they did

| # | Step | Worked? | Time | Notes (what was unclear, what they asked) |
|---|---|---|---|---|
| 1 | Logged in to the portal | | | |
| 2 | Registered their own SSH public key | | | |
| 3 | Created a VM (flavor ___, image ___) | | | |
| 4 | Opened a campus port to the VM (port ___) | | | |
| 5 | Connected to the VM from their own laptop (`ssh -p <port> <user>@<lab-pc>`) | | | |
| 6 | Ran nginx through the container service, exposed on a campus port | | | |
| 7 | Opened the nginx page from their laptop's browser | | | screenshot: `d2-container-nginx.png` |
| 8 | Looked at their usage / invoice | | | numbers: |
| 9 | Deleted the container, the VM and the port | | | |

## What failed and what we changed

| Problem | Fix (runbook / catalog change) | Retested? |
|---|---|---|
| | | |

## Invoice

Paste the tenant's usage (portal or `vdc_meter.py --report --tenant acceptance`), see
`d2-meter-report.json`.
