#!/bin/sh
# paas-spread.sh - our placement policy (role 5), made from the kit's scheduler/template.sh.
#
#  * spreads a tenant's guests over different PCs (laptops), not only different nodes: a container
#    host (ctr-<tenant>-N) goes to the laptop with the fewest guests of that tenant, so the PaaS
#    replicas on them end up on different laptops and one laptop pull takes only part of an app;
#  * the hint prefer_host=<host ID> keeps a guest on that PC when it fits there (paas-core asks for
#    the hub's PC, the one that is never pulled); when it doesn't fit, the guest goes elsewhere;
#  * then: booked RAM left after the guest, and idle CPU once the spokes report it.
#
# Install (main PC, in the kit folder):  sudo ./cluster.sh sched install /path/to/paas-spread.sh
#                                       sudo ./cluster.sh sched mode active
#                                       sudo ./cluster.sh hubctl tenant set <paas-tenant> policy paas-spread
# Try it:  ./paas-spread.sh < ../../../vdc-cluster/scheduler/examples/basic.txt
#          ../../../vdc-cluster/scheduler/test-plugin.sh ./paas-spread.sh
exec awk -v weights="${MY_WEIGHTS:-pc=3 group=3 mem=2 cpu=1}" '
function v(i, k, d) {            # number of node i, or d when unknown ("-" or missing)
  if (!((i, k) in N) || N[i, k] == "-" || N[i, k] == "") return d
  return N[i, k] + 0
}
function clamp(x) { return x < 0 ? 0 : (x > 100 ? 100 : x) }

# ==== EDIT from here ==================================================================
function room(i) {               # booked RAM left on node i after this guest
  return v(i, "mem_total", 0) - v(i, "reserve", 0) - v(i, "booked_mem", 0) - R["mem"]
}
function preferred_fits(   j) {  # does a usable node exist on the preferred PC?
  if (pref_known) return pref_ok
  pref_known = 1; pref_ok = 0
  if (R["hint_prefer_host"] == "") return 0
  for (j = 1; j <= n; j++)
    if (N[j, "safe"] == "1" && N[j, "host"] == R["hint_prefer_host"] && room(j) >= 0) pref_ok = 1
  return pref_ok
}
function policy_filter(i) {
  if (room(i) < 0) return "not enough booked RAM"
  if (v(i, "mem_avail", 99999) - 128 < R["mem"]) return "not enough measured RAM"
  if (preferred_fits() && N[i, "host"] != R["hint_prefer_host"]) return "hint prefer_host=" R["hint_prefer_host"]
  return ""
}

function policy_score(i) {
  P[i, "pc"] = 100 - 40 * v(i, "host_tenant_guests", 0)      # the tenant elsewhere on this laptop
  P[i, "group"] = 100 - 60 * v(i, "host_group_guests", 0)    # same group on this laptop
  P[i, "mem"] = 100 * room(i) / v(i, "mem_total", 1)
  P[i, "cpu"] = 100 - v(i, "cpu_busy", 50)
}
# ==== EDIT up to here =================================================================

# ---- plumbing: parse, weigh, rank, print (the same in every sh plug-in) ---------------
function kv(prefix, i,   j, p) {
  for (j = 2; j <= NF; j++) {
    p = index($j, "=")
    if (p > 1) { if (prefix == "R") R[substr($j, 1, p - 1)] = substr($j, p + 1)
                 else N[i, substr($j, 1, p - 1)] = substr($j, p + 1) }
  }
}
BEGIN {
  np = split(weights, wl, " ")
  for (k = 1; k <= np; k++) { split(wl[k], a, "="); part[k] = a[1]; W[a[1]] = a[2] + 0 }
}
/^#/ || NF == 0 { next }
$1 == "REQUEST" { kv("R"); next }
$1 == "NODE"    { n++; kv("N", n); next }
END {
  m = 0; nskip = 0
  for (i = 1; i <= n; i++) {
    if (N[i, "safe"] != "1") { skip[++nskip] = N[i, "name"] " kit: " N[i, "why"]; continue }
    r = policy_filter(i)
    if (r != "") { skip[++nskip] = N[i, "name"] " " r; continue }
    policy_score(i)
    tot = 0; ws = 0; det = ""
    for (k = 1; k <= np; k++) {
      x = clamp(P[i, part[k]]); tot += W[part[k]] * x; ws += W[part[k]]
      det = det sprintf(" %s=%d", part[k], x)
    }
    S[i] = ws > 0 ? tot / ws : 0; D[i] = det; ok[++m] = i
  }
  # best first; ties: fewer guests, then name
  for (a1 = 2; a1 <= m; a1++) {
    t = ok[a1]
    for (b = a1 - 1; b >= 1; b--) {
      o = ok[b]
      if (S[o] > S[t] || (S[o] == S[t] && (v(o, "guests", 0) < v(t, "guests", 0) ||
          (v(o, "guests", 0) == v(t, "guests", 0) && N[o, "name"] <= N[t, "name"])))) break
      ok[b + 1] = o
    }
    ok[b + 1] = t
  }
  if (m > 0) print "CHOICE", N[ok[1], "name"]
  else print "NONE no node fits " R["name"] " (" R["mem"] " MB, " R["vcpus"] " vCPU)"
  for (k = 1; k <= m; k++) printf "RANK %s %.1f%s\n", N[ok[k], "name"], S[ok[k]], D[ok[k]]
  for (k = 1; k <= nskip; k++) print "SKIP", skip[k]
  exit (m > 0 ? 0 : 2)
}'
