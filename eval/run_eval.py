"""Run the evaluation: system x case x trial, with state reset before every trial.

    python eval/run_eval.py --split dev --systems agent,baseline --trials 3
    python eval/run_eval.py --split dev --cases parallel_order,extra_arg_simple --trials 1 --no-judge

Outputs eval/results/<run>/results.shard<i>.jsonl (+ meta). Merge shards with eval/summarize.py;
scripts/eval.sh does everything.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import sys
import tempfile
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

import yaml  # noqa: E402

from bfcl_probe import config  # noqa: E402
from bfcl_probe.agent import runner  # noqa: E402
from bfcl_probe.baseline.single_call import run_baseline  # noqa: E402
from bfcl_probe.corpus import search  # noqa: E402
from bfcl_probe.store import db  # noqa: E402

import graders  # noqa: E402
import metrics  # noqa: E402


def load_cases(split: str) -> list[dict]:
    splits = ["dev", "holdout"] if split == "all" else [split]
    cases = []
    for s in splits:
        for c in yaml.safe_load((ROOT / "eval" / "cases" / f"{s}.yaml").read_text()):
            cases.append({**c, "split": s})
    return cases


class TrialEnv:
    """Fresh DBs + case env overrides for one trial; restores everything after."""

    def __init__(self, case: dict, tmp: Path):
        self.over = {"APP_DB": str(tmp / "app.db"), "CHECKPOINT_DB": str(tmp / "ckpt.db"),
                     "FAULT_AFTER_STEP": "0", "FAULT_CHECKER": "", "BFCLP_EXTRA_DOCS": ""}
        for k, v in (case.get("env") or {}).items():
            self.over[k] = str(ROOT / v) if k == "BFCLP_EXTRA_DOCS" else str(v)

    def __enter__(self):
        self.saved = {k: os.environ.get(k) for k in self.over}
        os.environ.update(self.over)
        search._docs.cache_clear()
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        search._docs.cache_clear()


def run_agent_trial(case: dict) -> dict:
    policy = case.get("approval", "deny")
    t0 = time.time()
    res = asyncio.run(runner.run(case["question"], approval_policy=policy, human=None,
                                 fault_after_step=case.get("fault_after_step", 0)))
    if res.get("status") == "interrupted":  # the interruption case: resume once
        res = asyncio.run(runner.run(None, thread_id=res["thread_id"], approval_policy=policy, human=None))
        res["resumed"] = True
    res["latency_s"] = round(time.time() - t0, 2)
    res["system"] = "agent"
    res["tool_calls"] = res.get("trace_summary", {}).get("tool_calls", 0)
    return res


def run_baseline_trial(case: dict) -> dict:
    res = run_baseline(case["question"])
    res["tool_calls"] = 0
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="dev", choices=["dev", "holdout", "all"])
    ap.add_argument("--systems", default="agent,baseline")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--cases", default="")
    ap.add_argument("--no-judge", action="store_true")
    ap.add_argument("--out", default="", help="results dir (shared by shards)")
    ap.add_argument("--shard", default="0/1", help="i/n: run every n-th case starting at i")
    a = ap.parse_args()

    cases = load_cases(a.split)
    if a.cases:
        want = set(a.cases.split(","))
        cases = [c for c in cases if c["id"] in want]
    si, sn = map(int, a.shard.split("/"))
    cases = cases[si::sn]
    systems = a.systems.split(",")
    out_dir = Path(a.out) if a.out else ROOT / "eval" / "results" / time.strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    s = config.settings()
    meta = {"model": s.model, "judge_model": s.judge_model, "temperature": s.temperature,
            "provider_order": s.provider_order, "split": a.split, "trials": a.trials,
            "systems": systems, "cases": [c["id"] for c in cases]}
    (out_dir / f"meta.shard{si}.json").write_text(json.dumps(meta, indent=2))
    res_file = out_dir / f"results.shard{si}.jsonl"
    print(f"{len(cases)} cases x {len(systems)} systems x {a.trials} trials -> {out_dir}")

    rows = []
    for c in cases:
        for sys_name in systems:
            for t in range(a.trials):
                with tempfile.TemporaryDirectory(prefix="bfclp-eval-") as tmp, TrialEnv(c, Path(tmp)):
                    try:
                        # agent_v1 = first version (no report repair); agent = final version
                        os.environ["DISABLE_REPAIR"] = "1" if sys_name == "agent_v1" else "0"
                        res = run_baseline_trial(c) if sys_name == "baseline" else run_agent_trial(c)
                        res["system"] = sys_name
                        err = None
                    except Exception as e:  # a crash is a failed trial, not a crashed eval
                        res, err = {"system": sys_name, "status": "error", "latency_s": 0, "cost_usd": 0}, repr(e)[:300]
                    n_issues = len(db.list_issues(db.connect())) if sys_name != "baseline" else 0
                    g = graders.grade(c, res, n_issues)
                    if not a.no_judge and res.get("report"):
                        from judge import judge

                        observed = [{"task_id": ck["task_id"], "label": r["label"], "text": r.get("text"),
                                     "valid": r["valid"], "error_type": r.get("error_type")}
                                    for ck in res.get("checks", []) for r in ck.get("results", [])]
                        g.update(judge(c["question"], res["report"], observed))
                    row = {"case_id": c["id"], "split": c["split"], "kind": c["kind"], "system": sys_name,
                           "trial": t, **g, "pass": graders.passed(g), "error": err,
                           "cost_usd": res.get("cost_usd", 0.0), "latency_s": res.get("latency_s", 0),
                           "tool_calls": res.get("tool_calls", 0), "thread_id": res.get("thread_id"),
                           "trace": res.get("trace"), "report": res.get("report")}
                    rows.append(row)
                    with open(res_file, "a") as f:
                        f.write(json.dumps(row, default=str) + "\n")
                    print(f"{'PASS' if row['pass'] else 'FAIL'} {sys_name:8} {c['id']:28} t{t} "
                          f"status={g['status']} verdict={g.get('verdict')} ${row['cost_usd']:.4f} {row['latency_s']}s"
                          + (f" err={err}" if err else ""))

    summary = metrics.aggregate(rows)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    with open(out_dir / "table.csv", "w", newline="") as f:
        cols = ["case_id", "split", "kind", "system", "trial", "pass", "status", "verdict", "status_ok", "verdict_ok",
                "citations_valid", "must_cite_ok", "probes_reproduce", "approval_ok", "judge_pass", "cost_usd", "latency_s",
                "tool_calls", "thread_id"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
