"""Aggregate trial rows into per-system metrics: pass@k, pass^k, cost, latency."""
from __future__ import annotations

from collections import defaultdict
from statistics import mean, median


def aggregate(rows: list[dict]) -> dict:
    out = {}
    by_sys = defaultdict(list)
    for r in rows:
        by_sys[r["system"]].append(r)
    for sys_name, rs in by_sys.items():
        by_case = defaultdict(list)
        for r in rs:
            by_case[r["case_id"]].append(r["pass"])
        k = max(len(v) for v in by_case.values())
        out[sys_name] = {
            "cases": len(by_case),
            "trials_per_case": k,
            "pass_rate": round(mean(r["pass"] for r in rs), 3),
            f"pass@{k}": round(mean(any(v) for v in by_case.values()), 3),
            f"pass^{k}": round(mean(all(v) for v in by_case.values()), 3),
            "mean_cost_usd": round(mean(r["cost_usd"] for r in rs), 5),
            "total_cost_usd": round(sum(r["cost_usd"] + r.get("judge_cost_usd", 0) for r in rs), 4),
            "median_latency_s": round(median(r["latency_s"] for r in rs), 1),
            "mean_tool_calls": round(mean(r.get("tool_calls", 0) for r in rs), 1),
            "by_kind": {kind: round(mean(r["pass"] for r in rs if r["kind"] == kind), 2)
                        for kind in sorted({r["kind"] for r in rs})},
        }
    return out
