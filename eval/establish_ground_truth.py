"""Establish ground truth for every case with a gt_probe, using BFCL's own checker.

Writes eval/ground_truth/<split>.json with observed control/probe/negative results
and flags any case whose expected.verdict disagrees with the observation.
Review the output by hand before running the comparison (README requirement).

    python eval/establish_ground_truth.py [--split dev|holdout|all]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402

from bfcl_probe.corpus.build import corpus_version  # noqa: E402
from bfcl_probe.grader.checker import run_checker  # noqa: E402
from bfcl_probe.grader.probes import make_probe  # noqa: E402


def establish(split: str) -> int:
    cases = yaml.safe_load((ROOT / "eval" / "cases" / f"{split}.yaml").read_text())
    out, problems = {}, 0
    for c in cases:
        gp = c.get("gt_probe")
        if not gp:
            out[c["id"]] = {"verdict": None, "note": "no probe (status-only case)"}
            continue
        pr = make_probe(gp["task"], gp["op"], gp.get("params", {}))
        if "error" in pr:
            print(f"XX {c['id']}: {pr['error']}")
            problems += 1
            continue
        res = run_checker(gp["task"], [{"label": l, "text": pr[l]} for l in ("control", "probe", "negative")], use_cache=False)
        by = {r["label"]: r for r in res["results"]}
        controls_ok = by["control"]["valid"] is True and by["negative"]["valid"] is False
        verdict = "accepted" if by["probe"]["valid"] else "rejected"
        exp = c.get("expected", {}).get("verdict")
        flag = "OK" if controls_ok and exp == verdict else "XX"
        if flag == "XX":
            problems += 1
        print(f"{flag} {c['id']:28} {gp['task']:22} {gp['op']:16} probe={verdict:8} expected={exp} controls_ok={controls_ok}")
        out[c["id"]] = {"task": gp["task"], "op": gp["op"], "params": gp.get("params", {}),
                        "verdict": verdict, "controls_ok": controls_ok, "diff": pr["diff"],
                        "results": {l: {"text": by[l]["text"], "valid": by[l]["valid"],
                                        "error_type": by[l]["error_type"]} for l in by}}
    dest = ROOT / "eval" / "ground_truth" / f"{split}.json"
    dest.write_text(json.dumps({"corpus_version": corpus_version(), "established_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                "cases": out}, indent=2))
    print(f"-> {dest}  ({problems} problem(s))")
    return problems


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="all", choices=["dev", "holdout", "all"])
    a = ap.parse_args()
    splits = ["dev", "holdout"] if a.split == "all" else [a.split]
    sys.exit(1 if sum(establish(s) for s in splits) else 0)
