#!/bin/sh
# ci-env.sh - first step of every infra job: tools on the PATH, the SSH key, and the generated
# passwords written back into a .secrets folder outside the work tree (a fresh checkout would
# otherwise make new ones and break paasd's tokens and the database logins).
set -eu
venv=${VDC_CI_VENV:-$HOME/vdc-ci}
[ -x "$venv/bin/ansible-playbook" ] || { echo "::error::no Ansible in $venv: run paas/infra/setup-runner.sh"; exit 1; }
echo "$venv/bin" >>"$GITHUB_PATH"
PATH=$venv/bin:$PATH
ansible-galaxy collection install -r paas/infra/requirements.yml >/dev/null

[ -n "${VDC_API:-}" ] || { echo "::error::set the repository variable VDC_API"; exit 1; }
[ -n "${VDC_USER:-}" ] && [ -n "${VDC_PASS:-}" ] || { echo "::error::set the secrets VDC_USER and VDC_PASS"; exit 1; }

dir=$HOME/.vdc-secrets/paas
mkdir -p "$dir" && chmod 700 "$dir"
put() { [ -n "$2" ] && printf '%s' "$2" >"$dir/$1" && chmod 600 "$dir/$1"; return 0; }
put paas_deploy_token "${PAAS_DEPLOY_TOKEN:-}"
put paas_read_token "${PAAS_READ_TOKEN:-}"
put db_saas "${DB_SAAS:-}"
put db_saas_staging "${DB_SAAS_STAGING:-}"
echo "VDC_SECRETS_DIR=$dir" >>"$GITHUB_ENV"

if [ -n "${VDC_SSH_KEY:-}" ]; then
    mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
    printf '%s\n' "$VDC_SSH_KEY" >"$HOME/.ssh/id_ed25519" && chmod 600 "$HOME/.ssh/id_ed25519"
    ssh-keygen -y -f "$HOME/.ssh/id_ed25519" >"$HOME/.ssh/id_ed25519.pub"
fi
echo "tenant user $VDC_USER, API $VDC_API, secrets in $dir"
