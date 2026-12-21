# Demo script: Kelompok 5 (30 minutes)

What each of us says and types, in order. Commands run in two places: **[S2]** is an SSH session
on the hub's lab PC (`<lab-pc>`, server02), **[LAP]** is a laptop on the campus network, outside
the cluster. `<host-2>` is the second lab PC (server03, spokes hv201 and hv202).

Two of us present; rehearse the whole thing once with a stopwatch.

| Who | Leads | Also |
|---|---|---|
| whaleees | part 1 (provider, customer, bill), part 2 (the platform) | the runner and the meter before the start |
| Bradley | part 4 (scaling), part 5 (the pull) | the SSH windows, the checks before the start, "Afterwards" |
| both | part 3 (two teams, isolation) | one browser each |

---

## The day, start to end

| When | Who | What |
|---|---|---|
| T−60 min | Bradley | Log in: one SSH window on server02 (main), a second on server02 (watch), one on `<host-2>`. Run "One hour before" below. |
| T−45 | whaleees | Start the GitHub runner on the WSL laptop; check the repository variables; prepare the one-line change on a branch. |
| T−40 | everyone | Open on the laptop: API docs, portal (logged out), Notes, GitHub Actions, the probe in PowerShell (not started). Close everything private; set the browser zoom so the projector is readable. |
| T−30 | whaleees | Run the meter report once (part 1c), so you know it prints. |
| T−15 | Bradley | Last check: `vdc hubctl nodes` (5 Ready), `vdc hubctl vms` (one `ctr-paas-N` on hv201/hv202), `paas status saas` (2 healthy). |
| T−5 | everyone | Phones silent; this script open on one screen; stopwatch ready. |
| 0:00–10:00 | whaleees | Part 1: provider, a customer serving themself (delete their container **and its host** after), the bill. |
| 10:00–14:00 | both | Part 3: two teams, isolation. End with: "now please pull the second machine." |
| 14:00–20:00 | Bradley | Part 5: the pull, read out the timeline, then "Bring it back". |
| 20:00–25:00 | Bradley | Part 4: load test, 2 → 3 replicas. |
| 25:00–30:00 | whaleees | Part 2: the platform: CLI, the pipeline (live only if 5 min are left, else the screenshots). |
| after | Bradley | "Afterwards" at the end of this script. |

### Why this order: memory

Every new container host needs 1,024 MB free on **one** spoke, and after the platform, the SaaS
and the paas-core VM only two spokes have that: hv101 (server02) and hv202 (`<host-2>`). Each of
these takes one such slot while it runs: the customer's container (part 1b), the replacement
replica after the pull (part 5, and it must be on server02), the third replica (part 4), the
pipeline's staging replica and its rolling update (part 2). So the pull comes before anything else
can take server02's slot, the customer's container host is deleted right after part 1b, and the
pipeline runs last. On 21/12 a rolling update with no free slot was stopped by paasd after three
tries while the old version kept running (`evidence/d3-cli.txt`): safe, but not what we want to
show.

---

## One hour before

**[S2]**, in this order. Keep this terminal open for the whole demo.

```bash
cd ~/fp-kelompok5-cloudcomputing && git pull
export PAAS_URL=http://10.100.20.10:8080
export PAAS_TOKEN="$(cat paas/infra/.secrets/paas_deploy_token)"
alias vdc='sudo ~/fp-kelompok5-cloudcomputing/kit/vdc-cluster/cluster.sh'
vdc hubctl nodes                # hub, hv101, hv102, hv201, hv202: all Ready
vdc cloud status                # api, worker, meter running
ss -ltn | grep -E ':(8080|8091|36100) '   # portal, containers, API listening
python3 paas/paas.py list       # saas and saas-staging, rollout done
python3 paas/paas.py status saas
vdc hubctl vms                  # one ctr-paas-N on hv101/hv102, one on hv201/hv202
```

Checklist:

- [ ] All five nodes `Ready`. If hv201/hv202 are not: on `<host-2>`, `cd ~/vdc-host-2 && sudo ./cluster.sh net-up`.
- [ ] Two free slots: `vdc hubctl nodes` shows **1465** MB free on hv101 and on hv202. If a
  leftover VM sits there (`vdc hubctl vms`: e.g. the acceptance test's `ctr-acceptan-1`, or a
  `hello`), remove it first (portal as that tenant: delete the container, then the empty container host).
- [ ] `saas`: 2 healthy replicas, one container host on `<host-2>`'s spokes, router `(ok)`.
  If both replicas are on server02: `python3 paas/paas.py autoscale saas --min 1 --max 1 --rps 15`,
  wait 5 min, then `--min 2 --max 2`, wait 4 min, check `vdc hubctl vms` again.
- [ ] Repository variables `SAAS_MIN_REPLICAS=2`, `SAAS_MAX_REPLICAS=3` (Settings → Secrets and
  variables → Actions → Variables). Without them a pipeline run resets production to 1–2 replicas.
- [ ] The self-hosted runner is started (`~/actions-runner/run.sh` on the WSL laptop): "Listening for Jobs".
- [ ] A one-line change ready on a branch, e.g. a footer text in `saas/app/templates/`.
- [ ] **[LAP]** these open in a browser and are bookmarked: `http://<lab-pc>:36100/docs`,
  `http://<lab-pc>:8080/` (portal), `http://<lab-pc>:47001/` (Notes).
- [ ] **[LAP]** the scaling graph exists (`python3 evidence/plot_scaling.py` on the load-test CSV),
  and `hey` works where the load test runs (WSL).
- [ ] The provider password (`vdc cloud admin`) and the meter command (part 1c) work. Keep passwords
  in a private note, never on the projector.

If something is broken and can't be fixed in 15 minutes, use the recorded evidence (`evidence/`)
and say that it is a recording.

---

## Part 1: the provider (0:00–10:00)

### 1a. Our cloud and its catalog (whaleees, 2 min)

> "We run a small cloud on two lab PCs. Server02 is the fixed host: the hub, two spokes and our
> platform's control VM. A second PC joins over WireGuard and adds two more spokes. Customers never
> get a shell on our machines; they use the portal or the REST API."

```bash
[S2] vdc hubctl nodes
[S2] export VDC_API=http://127.0.0.1:36100 VDC_PROVIDER_USER=admin
[S2] read -rsp 'Provider password: ' VDC_PROVIDER_PASS; echo; export VDC_PROVIDER_PASS
[S2] python3 provider/apply-catalog.py --check
```

> "The catalog is code: four machine types priced by RAM, because on 8 GB machines memory runs out
> first. Running the script again changes nothing."

Show `provider/service-catalog.md` for 20 seconds.

### 1b. A customer serves themself (whaleees, 5 min)

**[LAP]** Portal, logged in as the provider (`admin`): Tenants → onboard tenant `demo`, standard
quota, admin `demo-admin`. Note the password it shows (privately).

**[LAP]** A private browser window, logged in as `demo-admin`:

1. VM instances → create: flavor `tiny`, image `cirros` (or `small` + `alpine`). Point at the cost
   estimate and the equivalent REST request on the form.
2. Open a campus port to it (port 22); show the ssh command the portal gives.
3. Containers → run `nginx:alpine`, port 80, exposed on a campus port. The first container makes a
   container host VM (1–3 min): talk while it starts.
4. Open the nginx URL in a new tab.

> "Nobody on our side did anything: on-demand self-service. The address is a campus port on our
> lab PC: broad network access. The VM and the container host were placed by the hub's scheduler
> on whichever node had room: resource pooling."

Then, still as `demo-admin`: delete the container, **then the now empty container host**
(Container hosts → delete), then the VM. The container host is a 1 GB VM that stays otherwise, and
part 5 needs that memory.

### 1c. What it costs (whaleees, 3 min)

**[LAP]** Portal as `admin`: Billing → usage by tenant, an invoice.

```bash
[S2] export VDC_METER_USER=admin; read -rsp 'Meter password: ' VDC_METER_PASSWORD; echo; export VDC_METER_PASSWORD
[S2] python3 kit/vdc-portal/vdc_meter.py --config ~/.vdc-meter/metrics.json --report --tenant paas
```

> "Three levels on one bill: VM-hours of the container hosts; the containers' reserved vCPU and
> memory; and from our own platform, replica-hours and requests per app, and requests per SaaS
> customer. Measured service at every layer."

Fallback: `evidence/d4-usage-combined.json`.

---

## Part 2: the platform (25:00–30:00, whaleees)

Only if 5 minutes are left, start the pipeline live; otherwise skip to the screenshots below.

**[LAP]** GitHub: merge the one-line change into `main`. Open the Actions tab.

While it runs (or instead), the CLI on the live platform:

```bash
[S2] python3 paas/paas.py list
[S2] python3 paas/paas.py events saas | tail -15     # what the platform did during the pull and the load test
[S2] python3 paas/paas.py usage
```

> "Every app gets the same thing from one command, `paas deploy`: paasd asks the container service
> for room, the container service creates a container host VM in our own PaaS tenant if needed,
> then the replicas and an nginx router with a fixed campus port. Our PaaS is a customer of our own
> IaaS, like the demo tenant earlier. The whole platform is Ansible: running `site.yml` a second
> time changes nothing."

Show `evidence/d3-cli.txt` (deploy, env, logs, delete on the sample app) and
`evidence/d3-site-second.txt` (`changed=0`) instead of deploying live: there is no memory for it.

Back to Actions: test → build → staging (deploy + smoke test) → production (rolling update + smoke
test). When production is green:

```bash
[S2] python3 paas/paas.py status saas        # the new image tag, 2 healthy replicas
```

> "The same image went through staging first. Production gets it one replica at a time, so the
> app never stops; if the smoke test fails, the job puts the previous image back."

If the pipeline is slow, carry on and come back to it at the end. Fallback: screenshots of the
green run and of the failing-test run (`demo/d4-failing-test`: CI caught a wrong assertion and
nothing was deployed).

---

## Part 3: the SaaS and its customers (10:00–14:00, both)

**[LAP]** Two people, two browsers (one normal, one private), both on `http://<lab-pc>:47001/`:

1. Each signs up a different team ("Team A", "Team B").
2. Each writes a note: "Team A only", "Team B only".
3. Refresh both, sign out, sign in again: each sees only its own note.

> "One deployment and one database serve every team. PostgreSQL row-level security filters every
> query by the signed-in team, and the app's database role cannot bypass it. Even a bug in our
> code can't show Team A's notes to Team B."

---

## Part 4: elasticity (20:00–25:00, Bradley)

```bash
[S2] python3 paas/paas.py autoscale saas --min 2 --max 3 --rps 15
[S2] watch -n 5 'python3 paas/paas.py status saas; python3 paas/paas.py hosts'
```

On the load-test machine (WSL laptop, outside the cluster):

```bash
sh evidence/loadtest.sh 180 40          # 40 clients for 3 minutes
```

> "paasd reads the request rate at the router every 10 seconds. Above 15 requests per second per
> replica for two samples, it adds a replica; if no host has room, the container service creates
> another container host VM. When the load stops it waits for a minute of quiet samples before
> scaling down, so it doesn't flap."

Point out `REQ/S` rising, replicas 2 → 3, a new container host. Show the recorded graph for the
full up-and-down curve.

---

## Part 5: the lecturer pulls a machine (14:00–20:00, Bradley)

Before the pull, show where things run:

```bash
[S2] vdc hubctl vms            # which ctr-paas-N is on <host-2> (hv201/hv202)
[S2] python3 paas/paas.py status saas
```

**[LAP]** the customer probe in PowerShell, kept on screen:

```powershell
while ($true) { $c = curl.exe -s -m 2 -o NUL -w "%{http_code}" http://<lab-pc>:47001/healthz; "$(Get-Date -Format HH:mm:ss) $c"; Start-Sleep 1 }
```

**[S2]** a second SSH window (export `PAAS_URL` and `PAAS_TOKEN` there too, and run `sudo true` first):

```bash
cd ~/fp-kelompok5-cloudcomputing
watch -n 5 'sudo ./kit/vdc-cluster/cluster.sh hubctl nodes; python3 paas/paas.py events saas | tail -8'
```

The pull: the lecturer unplugs `<host-2>`'s network cable. If they'd rather not touch lab
hardware, we cut it as in the rehearsal, on `<host-2>`: `date +%T; sudo ip link set vdc-wg down`.
Start the stopwatch.

What to expect, and to say as it happens (rehearsal on 21/12, report section 5):

| After | What we see | Say |
|---|---|---|
| ~15 s | events: "router now sends to N-1 replica(s)" | "The router stopped sending to the lost replica; the probe stays at 200." |
| ~30 s | `hubctl nodes`: hv201, hv202 NotReady | "The hub noticed: three missed polls." |
| ~35 s | "container host … does not answer (laptop gone?): evacuating it" | "paasd checked that the host itself is gone, not just slow." |
| ~1 min | "creating replica …" | "A replacement on the machine that is left." |
| ~3 min | "router now sends to N replica(s)" | "Full capacity again. Our target was 5 minutes." |

Stop the stopwatch at the "router now sends" line and say both numbers: customer downtime (failed
probe lines; 0 in the rehearsal) and the time to full capacity.

**Bring it back** (when the lecturer is done):

1. Check `<host-2>` for guests the hub has already replaced: `cd ~/vdc-host-2 && sudo ./cluster.sh ssh hv201 virsh list --all`
   (and `hv202`). Remove any `ctr-paas-N` listed there: `sudo ./cluster.sh ssh hv201 lab-guest del <name>`.
   If the cable was pulled, do this right after plugging it back in.
2. Cable back in, or `sudo ./cluster.sh net-up` on `<host-2>`.
3. **[S2]** `vdc hubctl nodes`: hv201 and hv202 Ready again within a minute or two.

If it isn't back after 5 minutes: runbook section 4, "If after 5 minutes it is not back".

---

## Questions we should be ready for

- **Why is the hub host never pulled?** It runs the hub, the cloud API and paas-core with the
  database. In a real cloud they'd be replicated (report section 9: the SPOF we'd fix first).
- **What if the router's host is pulled?** paasd makes a new router with the same campus port, but
  customers see errors until it runs (report section 5, what we would change).
- **Where do the replicas go after a machine returns?** They stay where they are; paasd doesn't
  rebalance yet. We rebalance by hand before the demo.
- **Who can see a tenant's traffic?** Anyone with root on a lab PC (report section 8, trust model).
- **Why was the router replaced on every scale change before?** The kit's `vdc-host` rejects an
  exec with more than one argument; routers now pull their config from paasd
  (`evidence/router-502.md`).

## Afterwards

```bash
[S2] python3 paas/paas.py autoscale saas --min 2 --max 2 --rps 15
[S2] python3 paas/paas.py events saas | tail -20 | sed 's/10\.28\.[0-9.]*/<lab-pc>/g' > ~/d5-demo-events.txt
```

Delete the `demo` tenant's leftovers in the portal, save the probe output, and write the real
pull's timeline into report section 5.
