#!/usr/bin/env python3
"""plot_scaling.py SAMPLES.csv [OUT.png] - the D4 graph: scale up and scale down during a load test.

SAMPLES.csv comes from `paas samples saas --since 1800 --csv` (loadtest.sh writes it). Three panels
share one time axis (never two y-scales on one chart): the request rate at the router, the
replicas (wanted by the autoscaler and healthy), and the container hosts under the platform.
The CSV itself is the table view of the same data.   pip install matplotlib
"""
import csv
import sys
from datetime import datetime

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

BLUE, ORANGE = "#257de0", "#f47230"            # categorical slots 1 and 2 (validated, light surface)
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def main():
    src = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else src.rsplit(".", 1)[0] + ".png"
    rows = list(csv.DictReader(open(src)))
    t = [datetime.fromisoformat(r["time"]) for r in rows]
    rps = [float(r["rps"]) for r in rows]
    want = [int(r["replicas_wanted"]) for r in rows]
    healthy = [int(r["replicas_healthy"]) for r in rows]
    hosts = [int(r["container_hosts"]) for r in rows]

    plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": INK2,
                         "xtick.color": INK2, "ytick.color": INK2, "axes.edgecolor": GRID})
    fig, (a1, a2, a3) = plt.subplots(3, 1, figsize=(10, 7.5), sharex=True,
                                     gridspec_kw={"height_ratios": [1.3, 1, 0.8], "hspace": 0.35})
    fig.patch.set_facecolor("white")

    a1.plot(t, rps, color=BLUE, lw=2)
    a1.set_title("Requests per second at the router", loc="left", fontsize=11, color=INK)

    a2.step(t, healthy, where="post", color=BLUE, lw=2.5, label="healthy", zorder=2)
    a2.step(t, want, where="post", color=ORANGE, lw=2, ls=(0, (4, 3)), label="wanted (autoscaler)", zorder=3)
    a2.set_title("Replicas of the SaaS", loc="left", fontsize=11, color=INK)
    a2.legend(loc="lower right", bbox_to_anchor=(1, 1.0), frameon=False, ncol=2, labelcolor=INK2, fontsize=9)
    a2.set_ylim(0, max(want + healthy) + 1)
    for series, label, dy in ((want, "wanted", 5), (healthy, "healthy", -11)):   # direct labels at the line ends
        a2.annotate(f"{label} {series[-1]}", (t[-1], series[-1]), xytext=(6, dy), textcoords="offset points",
                    color=INK2, fontsize=9, va="center")

    a3.step(t, hosts, where="post", color=BLUE, lw=2)
    a3.set_title("Container hosts (VMs) under the platform", loc="left", fontsize=11, color=INK)
    a3.set_ylim(0, max(hosts) + 1)

    for ax in (a1, a2, a3):
        ax.set_facecolor("white")
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.tick_params(length=0)
        if ax is not a2:
            ax.set_ylim(bottom=0)
    for ax in (a2, a3):
        ax.yaxis.set_major_locator(plt.MaxNLocator(integer=True))
    a3.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    a3.set_xlabel("time")
    fig.suptitle("Load test: the PaaS scales the SaaS up and back down", x=0.06, ha="left", fontsize=13, color=INK)
    fig.savefig(out, dpi=150, bbox_inches="tight")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
