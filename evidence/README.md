# evidence/

Screenshots, command output, load-test data and graphs, named by deliverable. No real IP
addresses: replace them with `<lab-pc>`, `<hub>`, `<laptop-N>` before committing
(`sed -i 's/10\.28\.[0-9.]*/<lab-pc>/g' file`).

| Deliverable | File(s) | How to make it |
|---|---|---|
| D1 | `d1-nodes.txt` | `sudo ./cluster.sh hubctl nodes` |
| D1 | `d1-docs-from-campus.png`, `d1-portal-from-campus.png` | screenshots from a campus PC outside the cluster |
| D1 | `d1-vm-ssh.txt` | the test tenant's VM: `ssh -p <guest port> alpine@<lab-pc>` from that PC |
| D2 | `d2-catalog-apply.txt` | `python3 provider/apply-catalog.py` (then again: no changes) |
| D2 | `d2-container-nginx.png` | a tenant's nginx container from the portal, opened on its campus port |
| D2 | `d2-meter-check.txt`, `d2-meter-report.json` | `vdc_meter.py --check`, `vdc_meter.py --report --since <date>` |
| D2 | `d2-acceptance.md` | the Phase 5 test: steps, what failed, the fix (team log line) |
| D2 | `d2-billing-overview.png`, `d2-invoices.png` | the test customer's billing pages in the portal |
| D3 | `d3-site-first.txt`, `d3-site-second.txt` | `ansible-playbook site.yml` twice; the second shows `changed=0` |
| D3 | `d3-cli.txt` | a teammate: `paas deploy`, `scale`, `logs`, `env`, `delete`, `list` |
| D4 | `loadtest-*.csv`, `loadtest-*.png`, `loadtest-*.events.txt` | `sh evidence/loadtest.sh 300 40` from a campus PC |
| D4 | `d4-usage-vm.txt`, `d4-usage-containers.txt`, `d4-usage-app.txt` | `/tenant/usage` of `paas`; `vdc_meter.py --report --tenant paas`; `paas usage` |
| D4 | `d4-isolation.png` | two browsers, two teams, each sees only its notes |
| D4 | `d4-pipeline-ok.png`, `d4-pipeline-stopped.png` | Actions runs: one commit reaching production, one stopped by a failing test |
| D5 | `d5-laptop-pull.txt` | `paas events saas` and `paas hosts` during the pull, with times |

`plot_scaling.py` draws the D4 graph from the CSV: request rate, replicas (wanted and healthy) and
container hosts on one time axis, in three panels.
