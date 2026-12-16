# tools/iac-lab

Unmodified copies of the course's iac-lab tools, so the runner has them in every checkout:
`vdc.py` (plan / apply / destroy of a `tenant.yaml`), `vdc_api.py` (its API client) and
`inventory.py` (an Ansible inventory from `GET /tenant/access`). Update them by copying the files
from iac-lab again; don't edit them here.

    pip install -r requirements.txt
    python tools/iac-lab/vdc.py plan -f paas/infra/tenant.yaml
