#!/bin/sh
# deploy.sh APP IMAGE - put the notes SaaS on our PaaS, with the PaaS CLI only (no PaaS internals).
#
#   PAAS_URL=http://<lab-pc>:<port> PAAS_TOKEN=<deploy token> \
#   SAAS_SECRET_KEY=... SAAS_USAGE_TOKEN=... ./saas/deploy.sh saas ghcr.io/<org>/saas:<sha>
#
# APP is saas (production: 2-4 replicas, autoscaled) or saas-staging (1 replica). Running it again
# with the same image changes nothing; a new image is a rolling update (paas deploy waits for it and
# fails if the new version does not come up, so the pipeline stops).
set -eu
app=${1:?usage: deploy.sh saas|saas-staging IMAGE}
image=${2:?usage: deploy.sh saas|saas-staging IMAGE}
here=$(cd "$(dirname "$0")" && pwd)
paas() { python3 "$here/../paas/paas.py" "$@"; }

: "${SAAS_SECRET_KEY:?set SAAS_SECRET_KEY (signs the login cookie; the same on every replica)}"
: "${SAAS_USAGE_TOKEN:?set SAAS_USAGE_TOKEN (the meter reads /api/usage with it)}"
version=${image##*:}

case $app in
  saas)         db=saas;         replicas=${SAAS_MIN_REPLICAS:-1}; set -- ;;
  # Leave room for a production replica on the same container host.
  saas-staging) db=saas_staging; replicas=1; set -- --mem 256 ;;
  *) echo "APP: saas or saas-staging" >&2; exit 2 ;;
esac

paas status "$app" >/dev/null 2>&1 || set -- "$@" --replicas "$replicas"
paas deploy "$app" "$image" --port 8080 --health /healthz --db "$db" "$@" \
    --env "SECRET_KEY=$SAAS_SECRET_KEY" --env "USAGE_TOKEN=$SAAS_USAGE_TOKEN" --env "APP_VERSION=$version" \
    --timeout "${DEPLOY_TIMEOUT:-900}"

if [ "$app" = saas ]; then
    # elasticity: one replica per 15 requests/second at the router. The defaults (1-2) fit the lab's
    # memory; set the repository variables SAAS_MIN_REPLICAS / SAAS_MAX_REPLICAS when there is more.
    paas autoscale saas --min "${SAAS_MIN_REPLICAS:-1}" --max "${SAAS_MAX_REPLICAS:-2}" --rps "${SAAS_RPS_PER_REPLICA:-15}"
fi
paas url "$app"
