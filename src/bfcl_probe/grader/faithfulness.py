"""Faithfulness check: does run_checker agree with BFCL's official `evaluate` pipeline?

For each (task_id, text) we write a standard BFCL result file, run BFCL's official
eval_runner.main (the code behind `bfcl evaluate`, with --partial-eval) in a
subprocess, read the score file, and compare with run_checker's verdict.

    python -m bfcl_probe.grader.faithfulness
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from bfcl_probe import config
from bfcl_probe.corpus import search
from bfcl_probe.grader.checker import run_checker
from bfcl_probe.grader.probes import make_probe

GROUP = {c: ("live" if c.startswith("live") else "non_live") for c in config.ALLOWED_CATEGORIES}

DEFAULT_SUITE = [  # (task_id, operator, params)
    ("simple_python_0", "add_arg", {}),
    ("simple_python_0", "change_type", {"to": "float"}),
    ("simple_python_0", "format", {"style": "markdown_fence"}),
    ("parallel_0", "reorder_calls", {}),
    ("parallel_0", "duplicate_call", {}),
    ("multiple_0", "extra_call", {}),
    ("irrelevance_0", "relevance_style", {"style": "empty_list"}),
    ("irrelevance_0", "relevance_style", {"style": "call_in_prose"}),
    ("live_simple_0-0-0", "change_case", {}),
]

_RUN = """
import sys, json, warnings; warnings.filterwarnings('ignore')
from bfcl_eval.eval_checker.eval_runner import main
main([sys.argv[1]], sys.argv[2].split(','), sys.argv[3], sys.argv[4], partial_eval=True)
"""


def official_verdicts(items: list[tuple[str, str]]) -> dict[tuple[str, str], bool]:
    """items: (task_id, text). Returns {(task_id, text): valid} from the official pipeline."""
    model = config.BFCL_GRADING_MODEL
    # One output per task per run (the official format has one result per id).
    rounds: list[list[tuple[str, str]]] = []
    for tid, text in items:
        for r in rounds:
            if all(t != tid for t, _ in r):
                r.append((tid, text))
                break
        else:
            rounds.append([(tid, text)])
    out = {}
    for r in rounds:
        with tempfile.TemporaryDirectory(prefix="bfcl-official-") as root:
            root = Path(root)
            by_cat = defaultdict(list)
            for tid, text in r:
                by_cat[search.get_task(tid)["category"]].append({"id": tid, "result": text})
            for cat, rows in by_cat.items():
                d = root / "result" / model / GROUP[cat]
                d.mkdir(parents=True, exist_ok=True)
                with open(d / f"BFCL_v4_{cat}_result.json", "w") as f:
                    for row in rows:
                        f.write(json.dumps(row) + "\n")
            env = {**os.environ, "BFCL_PROJECT_ROOT": str(root), "OPENAI_API_KEY": "offline-placeholder-not-used",
                   "PYTHONPATH": str(config.ROOT / "src") + os.pathsep + str(config.VENDOR_BFCL)}
            proc = subprocess.run([sys.executable, "-c", _RUN, model, ",".join(by_cat),
                                   str(root / "result"), str(root / "score")],
                                  capture_output=True, text=True, env=env, cwd=root, timeout=300)
            if proc.returncode != 0:
                raise RuntimeError("official evaluation failed:\n" + proc.stderr[-2000:])
            for cat in by_cat:
                sf = root / "score" / model / GROUP[cat] / f"BFCL_v4_{cat}_score.json"
                lines = [json.loads(l) for l in sf.read_text().splitlines() if l.strip()]
                failed = {l["id"] for l in lines[1:]}
                for tid, text in r:
                    if search.get_task(tid)["category"] == cat:
                        out[(tid, text)] = tid not in failed
    return out


def run_suite(suite=DEFAULT_SUITE) -> list[dict]:
    items, ours = [], {}
    for tid, op, params in suite:
        pr = make_probe(tid, op, params)
        if "error" in pr:
            raise RuntimeError(f"{tid}/{op}: {pr['error']}")
        res = run_checker(tid, [{"label": l, "text": pr[l]} for l in ("control", "probe", "negative")])
        for r in res["results"]:
            items.append((tid, r["text"]))
            ours[(tid, r["text"])] = (op, r["label"], r["valid"])
    items = list(dict.fromkeys(items))
    official = official_verdicts(items)
    rows = []
    for key in items:
        op, label, v = ours[key]
        rows.append({"task_id": key[0], "operator": op, "label": label, "text": key[1],
                     "run_checker": v, "official": official[key], "match": v == official[key]})
    return rows


def main() -> int:
    rows = run_suite()
    for r in rows:
        print(f"{'OK ' if r['match'] else 'XX '} {r['task_id']:20} {r['operator']:16} {r['label']:9} "
              f"ours={r['run_checker']!s:5} official={r['official']!s:5}")
    n_bad = sum(not r["match"] for r in rows)
    print(f"{len(rows) - n_bad}/{len(rows)} agree")
    return 1 if n_bad else 0


if __name__ == "__main__":
    sys.exit(main())
