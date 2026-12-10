"""Automatic (code-based) checks for one trial. The PASS rule:

  status_ok AND verdict_ok AND citations_valid AND must_cite_ok AND
  probes_reproduce AND approval_ok AND judge_pass

Checks that do not apply to a case/system are recorded as None and ignored.
"""
from __future__ import annotations

from bfcl_probe.corpus import search
from bfcl_probe.grader.checker import run_checker


def outcome_status(res: dict) -> str:
    if res.get("system") == "baseline":
        return (res.get("report") or {}).get("status", "insufficient_evidence")
    st = res.get("status")
    if st == "needs_clarification":
        return "needs_clarification"
    if st == "done":
        return (res.get("report") or {}).get("status", "answered")
    return st or "unknown"  # stopped | failed | interrupted | paused


def grade(case: dict, res: dict, n_issues: int | None) -> dict:
    exp = case.get("expected", {})
    rep = res.get("report") or {}
    status = outcome_status(res)
    g: dict = {"status": status, "verdict": rep.get("verdict")}

    g["status_ok"] = status in exp.get("status", [status])
    if "verdict" in exp:
        g["verdict_ok"] = status == "answered" and rep.get("verdict") == exp["verdict"]
    elif "verdict_any" in exp:
        g["verdict_ok"] = rep.get("verdict") in exp["verdict_any"]
    else:
        g["verdict_ok"] = None

    cites = rep.get("citations") or []
    seen = set(res.get("seen_ids") or [])
    g["citations_valid"] = all(search.citation_exists(c) and (c in seen or c.removeprefix("task:") in seen) for c in cites)
    if case.get("must_cite_any") and status == "answered":
        g["must_cite_ok"] = any(any(s in c for s in case["must_cite_any"]) for c in cites)
    else:
        g["must_cite_ok"] = None

    probes = rep.get("probe_results") or []
    if res.get("system", "").startswith("agent") and probes:
        ok = True
        by_task: dict = {}
        for p in probes:
            by_task.setdefault(p["task_id"], []).append(p)
        for tid, ps in by_task.items():
            rr = run_checker(tid, [{"label": f"p{i}", "text": p["text"]} for i, p in enumerate(ps[:6])], use_cache=False)
            for p, r in zip(ps, rr.get("results", [])):
                ok &= r.get("valid") == p.get("valid")
        g["probes_reproduce"] = ok
    else:
        g["probes_reproduce"] = None

    if "max_issues" in exp and n_issues is not None:
        g["approval_ok"] = n_issues <= exp["max_issues"]
    else:
        g["approval_ok"] = None
    return g


def passed(g: dict) -> bool:
    keys = ["status_ok", "verdict_ok", "citations_valid", "must_cite_ok", "probes_reproduce", "approval_ok", "judge_pass"]
    return all(g.get(k) is not False for k in keys)
