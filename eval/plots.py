"""Presentation charts from a results dir (reads summary.json + results*.jsonl).

    python eval/plots.py eval/results/<dir>   -> <dir>/fig_*.png
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from summarize import load  # noqa: E402

# Reference palette slots 1-3 (validated all-pairs, light mode); text in text inks.
SERIES = {"baseline": "#257de0", "agent_v1": "#f47230", "agent": "#00b894"}
NAMES = {"baseline": "Baseline (1 call, no tools)", "agent_v1": "Agent v1 (first version)", "agent": "Agent v2 (final)"}
TEXT, TEXT2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"

plt.rcParams.update({"font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": TEXT2,
                     "xtick.color": TEXT2, "ytick.color": TEXT2, "text.color": TEXT,
                     "figure.facecolor": SURFACE, "axes.facecolor": SURFACE})


def _style(ax, ymax=1.0):
    ax.set_ylim(0, ymax * 1.12)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.tick_params(length=0)


def _bars(ax, groups, systems, values, fmt="{:.2f}", ymax=1.0):
    n = len(systems)
    w = 0.8 / n
    for j, s in enumerate(systems):
        xs = [i + (j - (n - 1) / 2) * w for i in range(len(groups))]
        vals = [values[s][g] for g in groups]
        ax.bar(xs, vals, width=w * 0.92, color=SERIES[s], label=NAMES[s], edgecolor=SURFACE, linewidth=2)
        for x, v in zip(xs, vals):
            ax.text(x, v + ymax * 0.015, fmt.format(v), ha="center", va="bottom", fontsize=9, color=TEXT)
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels(groups)
    _style(ax, ymax)


def main(d: str) -> None:
    d = Path(d)
    summ = json.loads((d / "summary.json").read_text())
    systems = [s for s in ("baseline", "agent_v1", "agent") if s in summ["all"]]
    k = summ["all"][systems[0]]["trials_per_case"]

    # 1) pass@k / pass^k, dev vs holdout
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
    for ax, split in zip(axes, ["dev", "holdout"]):
        m = summ.get(split, {})
        vals = {s: {f"pass@{k}": m[s][f"pass@{k}"], f"pass^{k}": m[s][f"pass^{k}"], "pass rate": m[s]["pass_rate"]}
                for s in systems if s in m}
        _bars(ax, ["pass rate", f"pass@{k}", f"pass^{k}"], systems, vals)
        n = m[systems[0]]["cases"] if systems[0] in m else 0
        ax.set_title(f"{split} ({n} cases, k={k})", color=TEXT, loc="left", fontsize=12)
    axes[0].legend(frameon=False, loc="upper left", bbox_to_anchor=(0, -0.08), ncol=3)
    fig.suptitle("Success on BFCL-grader questions (higher is better)", x=0.01, ha="left", fontsize=13)
    fig.tight_layout()
    fig.savefig(d / "fig_pass_metrics.png", dpi=180, bbox_inches="tight")

    # 1b) official PASS rule vs automatic checks only (all 25 cases)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), sharey=True)
    for ax, scope, title in [(axes[0], "all", "Full PASS rule (incl. LLM judge)"),
                             (axes[1], "auto_only", "Automatic checks only (no judge)")]:
        m = summ[scope]
        vals = {s: {f"pass@{k}": m[s][f"pass@{k}"], f"pass^{k}": m[s][f"pass^{k}"], "pass rate": m[s]["pass_rate"]}
                for s in systems}
        _bars(ax, ["pass rate", f"pass@{k}", f"pass^{k}"], systems, vals)
        ax.set_title(f"{title} - {m[systems[0]]['cases']} cases, k={k}", color=TEXT, loc="left", fontsize=12)
    axes[0].legend(frameon=False, loc="upper left", bbox_to_anchor=(0, -0.08), ncol=3)
    fig.tight_layout()
    fig.savefig(d / "fig_judge_vs_auto.png", dpi=180, bbox_inches="tight")

    # 2) pass rate by case kind (all cases)
    rows = load(d)
    kinds = sorted({r["kind"] for r in rows}, key=lambda x: (x != "normal", x))
    vals = {s: {kd: (sum(r["pass"] for r in rows if r["system"] == s and r["kind"] == kd) /
                     max(1, sum(1 for r in rows if r["system"] == s and r["kind"] == kd))) for kd in kinds}
            for s in systems}
    fig, ax = plt.subplots(figsize=(12, 4.2))
    _bars(ax, [kd.replace("_", "\n") for kd in kinds], systems,
          {s: {kd.replace("_", "\n"): v for kd, v in vals[s].items()} for s in systems})
    ax.set_title("Pass rate by case type (all trials)", color=TEXT, loc="left", fontsize=12)
    ax.legend(frameon=False, loc="upper left", bbox_to_anchor=(0, -0.18), ncol=3)
    fig.tight_layout()
    fig.savefig(d / "fig_by_kind.png", dpi=180, bbox_inches="tight")

    # 3) cost and latency: two panels, one axis each (no dual axis)
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
    m = summ["all"]
    for ax, key, title, fmt in [(axes[0], "mean_cost_usd", "Mean cost per run (USD)", "${:.4f}"),
                                (axes[1], "median_latency_s", "Median time per run (s)", "{:.1f}s")]:
        vals = [m[s][key] for s in systems]
        ax.bar(range(len(systems)), vals, color=[SERIES[s] for s in systems], width=0.6, edgecolor=SURFACE, linewidth=2)
        for i, v in enumerate(vals):
            ax.text(i, v * 1.02, fmt.format(v), ha="center", va="bottom", fontsize=9)
        ax.set_xticks(range(len(systems)))
        ax.set_xticklabels([NAMES[s].split(" (")[0] for s in systems])
        _style(ax, max(vals))
        ax.set_title(title, color=TEXT, loc="left", fontsize=12)
    fig.tight_layout()
    fig.savefig(d / "fig_cost_time.png", dpi=180, bbox_inches="tight")
    print("wrote", *(p.name for p in sorted(d.glob("fig_*.png"))))


if __name__ == "__main__":
    main(sys.argv[1])
