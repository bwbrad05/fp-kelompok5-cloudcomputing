#!/bin/sh
# smoke.sh APP [VERSION] - is the SaaS up on its campus URL? The health URL answers with the
# expected version, and one real page renders. Exit 1 if not (the pipeline then rolls back).
set -eu
app=${1:?usage: smoke.sh APP [VERSION]}
want=${2:-}
here=$(cd "$(dirname "$0")" && pwd)
url=$(python3 "$here/../paas/paas.py" url "$app")
[ -n "$url" ] || { echo "smoke: $app has no URL" >&2; exit 1; }

for i in 1 2 3 4 5 6; do
    if health=$(curl -fsS --max-time 5 "${url}healthz"); then break; fi
    echo "smoke: ${url}healthz not answering yet ($i)"; sleep 5
done
echo "smoke: health $health"
echo "$health" | grep -q '"ok": *true' || { echo "smoke: not healthy" >&2; exit 1; }
if [ -n "$want" ]; then
    echo "$health" | grep -q "\"version\": *\"$want\"" || { echo "smoke: expected version $want" >&2; exit 1; }
fi
curl -fsS --max-time 5 "${url}signup" | grep -q 'Create a team' || { echo "smoke: the sign-up page is broken" >&2; exit 1; }
echo "smoke: $app ok at $url"
