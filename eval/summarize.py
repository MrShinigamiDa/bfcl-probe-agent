"""Merge results.*.jsonl in a results dir and compute metrics overall / per split.

    python eval/summarize.py eval/results/<dir>
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import metrics  # noqa: E402

COLS = ["case_id", "split", "kind", "system", "trial", "pass", "status", "verdict", "status_ok", "verdict_ok",
        "citations_valid", "must_cite_ok", "probes_reproduce", "approval_ok", "judge_pass", "cost_usd",
        "latency_s", "tool_calls", "error", "thread_id"]


def load(d: Path) -> list[dict]:
    rows = []
    for f in sorted(d.glob("results*.jsonl")):
        rows += [json.loads(l) for l in f.read_text().splitlines() if l.strip()]
    return rows


def main(d: str) -> dict:
    d = Path(d)
    rows = load(d)
    summary = {"all": metrics.aggregate(rows)}
    # Same PASS rule without the LLM judge (automatic checks only) - reported alongside.
    auto = ["status_ok", "verdict_ok", "citations_valid", "must_cite_ok", "probes_reproduce", "approval_ok"]
    auto_rows = [{**r, "pass": all(r.get(k) is not False for k in auto)} for r in rows]
    summary["auto_only"] = metrics.aggregate(auto_rows)
    for split in sorted({r["split"] for r in rows}):
        summary[split] = metrics.aggregate([r for r in rows if r["split"] == split])
    summary["n_rows"] = len(rows)
    summary["errors"] = sum(1 for r in rows if r.get("error"))
    (d / "summary.json").write_text(json.dumps(summary, indent=2))
    with open(d / "table.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r["split"], r["case_id"], r["system"], r["trial"])))
    for scope in ["all", "auto_only"] + [s for s in summary if s in {"dev", "holdout"}]:
        print(f"== {scope}")
        for sysname, m in summary[scope].items():
            k = m["trials_per_case"]
            print(f"  {sysname:9} cases={m['cases']:2} pass_rate={m['pass_rate']:.2f} pass@{k}={m[f'pass@{k}']:.2f} "
                  f"pass^{k}={m[f'pass^{k}']:.2f} mean_cost=${m['mean_cost_usd']:.4f} "
                  f"median_latency={m['median_latency_s']}s tools={m['mean_tool_calls']}")
    return summary


if __name__ == "__main__":
    main(sys.argv[1])
