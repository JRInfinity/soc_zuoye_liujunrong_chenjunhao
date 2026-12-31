"""Render the four-policy media grid and same-window policy comparisons."""

import argparse
from itertools import product
from pathlib import Path
from statistics import mean

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch

from media_boundary import CATEGORIES, CYCLES, FPS, POLICIES, atomic_csv, csv_rows

NAMES = {"rr": "Borrowing RR", "rt": "Static real-time priority", "slack": "4 μs slack",
         "slack-npu-rr": "4 μs slack + NPU round robin"}
LABELS = {"pass": "Pass", "cpu_only": "CPU", "media_only": "Media", "both": "Both", "missing": "N/A"}
COLORS = ("#218477", "#e3ad57", "#7361a0", "#a94e66", "#e7eaed")


def key(row):
    return int(row["fps"]), int(row["cycles"]), row["policy"]


def load(path):
    return {key(row): row for row in csv_rows(path) if row["status"] == "complete"} if path.is_file() else {}


def draw_policy(ax, policy, screen, long):
    palette = ListedColormap(COLORS)
    norm = BoundaryNorm(range(len(COLORS) + 1), palette.N)
    cells = [[screen.get((rate, cycles, policy), {}).get("outcome", "missing")
              for cycles in CYCLES] for rate in FPS]
    ax.imshow([[CATEGORIES.index(cell) for cell in row] for row in cells],
              origin="lower", aspect="auto", cmap=palette, norm=norm)
    for i, rate in enumerate(FPS):
        for j, cycles in enumerate(CYCLES):
            category = cells[i][j]
            verification = long.get((rate, cycles, policy))
            label = LABELS[category]
            if verification:
                result = verification["outcome"]
                label += "\nL" if result == category else "\nL: " + LABELS[result]
            ax.text(j, i, label, ha="center", va="center", fontsize=9,
                    color="white" if category in ("pass", "media_only", "both") else "#172331")
    passed = sum(cell == "pass" for row in cells for cell in row)
    measured = sum(cell != "missing" for row in cells for cell in row)
    label = f"{passed}/24 pass" if measured == 24 else f"{passed} pass, {measured} measured"
    ax.set_title(f"{NAMES[policy]}  ·  {label}", loc="left", fontsize=12, weight="bold")
    ax.set_xticks(range(len(CYCLES)), CYCLES)
    ax.set_yticks(range(len(FPS)), FPS)
    ax.set_xticks([k - 0.5 for k in range(len(CYCLES) + 1)], minor=True)
    ax.set_yticks([k - 0.5 for k in range(len(FPS) + 1)], minor=True)
    ax.grid(which="minor", color="white", linewidth=1.15)
    ax.tick_params(which="both", length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)


def render(root, screen, long):
    fig, axes = plt.subplots(2, 2, figsize=(12.6, 9.4), sharex=True, sharey=True)
    for ax, policy in zip(axes.flat, POLICIES):
        draw_policy(ax, policy, screen, long)
    axes[1, 0].set_xlabel("NPU compute cycles per tile (both NPUs)")
    axes[1, 1].set_xlabel("NPU compute cycles per tile (both NPUs)")
    axes[0, 0].set_ylabel("Media refresh rate (Hz)")
    axes[1, 0].set_ylabel("Media refresh rate (Hz)")
    fig.suptitle("2 ms screening: per-core CPU protection and media deadlines", fontsize=17, weight="bold", y=.972)
    legend = ["Pass", "CPU only failed", "Media only failed", "CPU and media failed", "Missing"]
    keys = [Patch(facecolor=c, label=l) for c, l in zip(COLORS, legend)]
    fig.legend(handles=keys,
               loc="lower center", ncol=5, frameon=False, bbox_to_anchor=(.5, .037))
    fig.text(.5, .024, f"{len(screen)}/96 screened. L = long-window result checked; "
                       f"L: label = outcome changed. {len(long)} long runs audited.",
             ha="center", color="#34485b", fontsize=9)
    fig.subplots_adjust(left=.085, right=.98, top=.9, bottom=.13, wspace=.2, hspace=.27)
    fig.savefig(root / "heatmaps.png", dpi=170)
    plt.close(fig)
    for policy in POLICIES:
        fig, ax = plt.subplots(figsize=(8, 5.4))
        draw_policy(ax, policy, screen, long)
        ax.set(xlabel="NPU compute cycles per tile (both NPUs)", ylabel="Media refresh rate (Hz)")
        fig.legend(handles=keys, loc="lower center", ncol=3, frameon=False, fontsize=8, bbox_to_anchor=(.5, .032))
        fig.text(.5, .018, "2 ms screening. L = long-window result checked; L: label = outcome changed.",
                 ha="center", color="#34485b", fontsize=8)
        fig.subplots_adjust(left=.13, right=.96, top=.9, bottom=.23)
        fig.savefig(root / f"heatmap-{policy}.png", dpi=170)
        plt.close(fig)


def summarize(root, screen, long):
    rows = []
    common_rows = []
    for mode, results in (("screen", screen), ("long", long)):
        for window in sorted({int(r["window_us"]) for r in results.values()}):
            group = {k: r for k, r in results.items() if int(r["window_us"]) == window}
            common = [(fps, cycles) for fps, cycles in product(FPS, CYCLES)
                      if all(group.get((fps, cycles, p), {}).get("outcome") == "pass" for p in POLICIES)]
            matched = [(fps, cycles) for fps, cycles in product(FPS, CYCLES)
                       if all((fps, cycles, p) in group for p in POLICIES)]
            for fps, cycles in common:
                common_rows.append(dict(scope=mode, window_us=window, fps=fps, cycles=cycles, **{
                    policy + "_tiles_per_second": group[(fps, cycles, policy)]["npu_combined_tiles_per_second"]
                    for policy in POLICIES}))
            for policy in POLICIES:
                observed = [r for (*_, p), r in group.items() if p == policy]
                reference = [group[(fps, cycles, policy)] for fps, cycles in common]
                matched_rows = [group[(fps, cycles, policy)] for fps, cycles in matched]
                rows.append(dict(scope=mode, window_us=window, policy=policy, observed=len(observed),
                                 matched_coordinates=len(matched), **{
                                     outcome: sum(row["outcome"] == outcome for row in observed)
                                     for outcome in CATEGORIES[:-1]},
                                 paired_pass=sum(r["outcome"] == "pass" for r in matched_rows),
                                 min_full_cpu_ratio=min((float(r["min_ipc"]) for r in observed), default=None),
                                 min_slice_cpu_ratio=min((float(r["worst_slice_ipc"]) for r in observed), default=None),
                                 points_with_slice_below_90=sum(float(r["worst_slice_ipc"]) < .90 for r in observed),
                                 common_pass=len(common),
                                 mean_common_tiles_per_second=mean(float(r["npu_combined_tiles_per_second"])
                                                                  for r in reference) if reference else None))
    if rows:
        atomic_csv(root / "policy_summary.csv", rows)
    atomic_csv(root / "common_throughput.csv", common_rows,
               ["scope", "window_us", "fps", "cycles", *(p + "_tiles_per_second" for p in POLICIES)])
    changes = []
    for full_key, later in sorted(long.items()):
        earlier = screen.get(full_key)
        if earlier:
            rate, cycles, policy = full_key
            changes.append(dict(fps=rate, cycles=cycles, policy=policy, long_window_us=later["window_us"],
                                screening=earlier["outcome"], long_outcome=later["outcome"],
                                changed=earlier["outcome"] != later["outcome"]))
    atomic_csv(root / "long_validation.csv", changes,
               ["fps", "cycles", "policy", "long_window_us", "screening", "long_outcome", "changed"])

    spans = []
    for rate, policy in product(FPS, POLICIES):
        group = [screen[(rate, cycles, policy)] for cycles in CYCLES if (rate, cycles, policy) in screen]
        if len(group) != len(CYCLES):
            continue
        dram = [float(r["dram_read_MBps"]) + float(r["dram_write_MBps"]) for r in group]
        npu = [sum(float(r[f"npu{i}_dram_{d}_MBps"]) for i, d in product(range(2), ("read", "write"))) for r in group]
        throughput = [float(r["npu_combined_tiles_per_second"]) for r in group]
        utilization = [float(r["dram_bus_util_pct"]) for r in group if r.get("dram_bus_util_pct")]
        spans.append(dict(fps=rate, policy=policy, min_dram_MBps=min(dram), max_dram_MBps=max(dram),
                          dram_span_pct=100 * (max(dram) - min(dram)) / mean(dram),
                          min_dram_bus_util_pct=min(utilization) if utilization else None,
                          max_dram_bus_util_pct=max(utilization) if utilization else None,
                          min_npu_dram_MBps=min(npu), max_npu_dram_MBps=max(npu),
                          min_npu_tiles_s=min(throughput), max_npu_tiles_s=max(throughput)))
    if spans:
        atomic_csv(root / "bandwidth_span.csv", spans)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    screen = load(args.root / "pilot.csv")
    screen.update(load(args.root / "tail120.csv"))
    screen.update(load(args.root / "results.csv"))
    long = load(args.root / "long" / "pilot.csv")
    long.update(load(args.root / "long" / "extra90.csv"))
    long.update(load(args.root / "long" / "results.csv"))
    render(args.root, screen, long)
    summarize(args.root, screen, long)
