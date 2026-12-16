#!/usr/bin/env bash
# setup-runner.sh REPO_URL TOKEN [NAME] - the self-hosted GitHub Actions runner for both pipelines,
# on a campus PC outside the cluster (Ubuntu/Debian, a normal user with sudo). Like iac-lab's
# ex4-cicd/runner/setup-runner.sh, plus Docker (image builds, the SaaS test database).
# TOKEN: repository > Settings > Actions > Runners > New self-hosted runner (valid for one hour).
set -euo pipefail
url=${1:?usage: setup-runner.sh REPO_URL TOKEN [NAME]}
token=${2:?usage: setup-runner.sh REPO_URL TOKEN [NAME]}
name=${3:-vdc-$(hostname)}
dir=$HOME/actions-runner
venv=$HOME/vdc-ci
here=$(cd "$(dirname "$0")" && pwd)

[ "$(id -u)" != 0 ] || { echo "run as a normal user (with sudo), not as root"; exit 1; }
case $(uname -m) in x86_64) arch=x64 ;; aarch64) arch=arm64 ;; *) echo "unsupported CPU $(uname -m)"; exit 1 ;; esac

echo "== packages: Docker, Python, git, curl, jq, gh"
sudo apt-get update -q
sudo apt-get install -y -q curl jq git openssh-client python3-venv docker.io gh
sudo usermod -aG docker "$(id -un)"

echo "== Ansible and the iac-lab tools' Python packages in $venv"
[ -x "$venv/bin/ansible-playbook" ] || python3 -m venv "$venv"
"$venv/bin/pip" install -q --upgrade pip ansible-core psycopg2-binary -r "$here/../../tools/iac-lab/requirements.txt"
"$venv/bin/ansible-galaxy" collection install -r "$here/requirements.yml"

echo "== SSH key for the tenant's VMs"
[ -f "$HOME/.ssh/id_ed25519" ] || ssh-keygen -q -t ed25519 -N '' -f "$HOME/.ssh/id_ed25519" -C "$name"

echo "== GitHub Actions runner in $dir"
if [ ! -x "$dir/config.sh" ]; then
    tag=$(curl -fsSL https://api.github.com/repos/actions/runner/releases/latest | jq -r .tag_name)
    mkdir -p "$dir"
    curl -fsSL "https://github.com/actions/runner/releases/download/$tag/actions-runner-linux-$arch-${tag#v}.tar.gz" | tar xz -C "$dir"
    sudo "$dir/bin/installdependencies.sh"
fi
cd "$dir"
./config.sh --unattended --url "$url" --token "$token" --name "$name" --labels vdc --replace
sudo ./svc.sh install "$(id -un)"
sudo ./svc.sh start
echo "runner '$name' (label vdc) runs as a service. Log out and in once so the docker group applies."
