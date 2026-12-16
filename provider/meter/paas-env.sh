#!/bin/sh
# paas-env.sh CMD... - runs CMD with the PaaS/SaaS metering settings from /opt/vdc-meter/paas.env
# (root-only file: the read token of paasd and the SaaS usage token), so they stay out of metrics.json.
#
# /opt/vdc-meter/paas.env:
#   PAAS_TENANT=paas
#   PAAS_URL=http://<lab-pc>:<paasd campus port>
#   PAAS_READ_TOKEN=<paas/infra/.secrets/paas_read_token>
#   SAAS_URL=http://<lab-pc>:<saas campus port>
#   SAAS_USAGE_TOKEN=<the SaaS app's USAGE_TOKEN>
#   PAAS_METER_STATE=/opt/vdc-meter/state/paas_usage.json
set -a
. "${PAAS_ENV:-/opt/vdc-meter/paas.env}"
set +a
exec "$@"
