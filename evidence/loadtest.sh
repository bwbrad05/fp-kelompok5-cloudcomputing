#!/bin/sh
# loadtest.sh [SECONDS] [CONCURRENCY] - the Phase 7 load test, from a campus PC outside the cluster.
# Ramps load onto the SaaS with `hey`, then stops and waits for the scale-down, while paasd records
# the request rate, replicas and container hosts every 10 s. Writes evidence/loadtest-<time>.csv
# (and .png with plot_scaling.py).
#
#   PAAS_URL=... PAAS_TOKEN=<read or deploy token> SAAS_API_KEY=<a customer's key> sh evidence/loadtest.sh 300 40
#   go install github.com/rakyll/hey@latest     (or: apt install hey)
set -eu
dur=${1:-300}
conc=${2:-40}
here=$(cd "$(dirname "$0")" && pwd)
paas() { python3 "$here/../paas/paas.py" "$@"; }
url=$(paas url saas)
stamp=$(date +%Y%m%d-%H%M)
out="$here/loadtest-$stamp"
cool=${COOLDOWN:-420}
key_hdr=""
[ -n "${SAAS_API_KEY:-}" ] && key_hdr="X-API-Key: $SAAS_API_KEY"
target="${url}api/notes"; [ -n "$key_hdr" ] || target="${url}signup"

echo "== before"; paas status saas; paas hosts
start=$(date +%s)
echo "== load: $conc clients for $dur s on $target"
if [ -n "$key_hdr" ]; then
    hey -z "${dur}s" -c "$conc" -H "$key_hdr" "$target" >"$out.hey.txt"
else
    hey -z "${dur}s" -c "$conc" "$target" >"$out.hey.txt"
fi
sed -n '1,20p' "$out.hey.txt"
echo "== load stopped; waiting $cool s for the scale-down"
i=0
while [ $i -lt "$cool" ]; do sleep 30; i=$((i + 30)); paas status saas | grep -E '^(replicas|autoscale)'; done
echo "== after"; paas status saas; paas hosts
since=$(( $(date +%s) - start + 120 ))
paas samples saas --since "$since" --csv >"$out.csv"
paas events saas >"$out.events.txt"
echo "samples: $out.csv  events: $out.events.txt"
python3 "$here/plot_scaling.py" "$out.csv" "$out.png" || echo "(pip install matplotlib for the graph)"
