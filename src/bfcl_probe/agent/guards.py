"""Deterministic guards: step order, limits, citation and report validation.

These are plain Python checks the model cannot talk its way around.
"""
from __future__ import annotations

import json
import re
import time

from bfcl_probe.config import Settings
from bfcl_probe.corpus import search

PROBE_TOOLS = {"make_probe", "run_checker"}


def collect_ids(obj, out: set | None = None) -> set:
    """Gather citation_id and task_id values from a tool result."""
    out = set() if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "citation_id" and isinstance(v, str):
                out.add(v)
            elif k == "task_id" and isinstance(v, str):
                out.add(v)
            else:
                collect_ids(v, out)
    elif isinstance(obj, list):
        for v in obj:
            collect_ids(v, out)
    return out


def limit_reason(state: dict, s: Settings, session_started: float | None = None) -> str | None:
    """Steps and cost are cumulative over the thread; time is per session (process),
    so time spent paused waiting for a human does not count."""
    if state.get("steps", 0) >= s.max_steps:
        return f"step limit reached ({s.max_steps})"
    if state.get("cost_usd", 0.0) >= s.max_cost_usd:
        return f"cost limit reached (${s.max_cost_usd:.2f})"
    if time.time() - (session_started or state.get("started_at", time.time())) >= s.max_seconds:
        return f"time limit reached ({s.max_seconds:.0f}s)"
    return None


def check_tool_allowed(name: str, state: dict) -> str | None:
    if name in PROBE_TOOLS:
        if not state.get("claim"):
            return "Blocked: call record_claim first."
        if not state.get("prediction"):
            return "Blocked: call record_prediction (with at least one code citation) before probing."
    return None


def check_prediction(args: dict, seen: list[str]) -> str | None:
    cites = args.get("citation_ids") or []
    unknown = [c for c in cites if c not in seen]
    if unknown:
        return f"Rejected: citation IDs not returned by any tool in this run: {unknown}"
    if not any(c.startswith("code:") for c in cites):
        return "Rejected: cite at least one code: citation (use search_code / read_source first)."
    return None


def controls_ok(checks: list[dict], task_id: str) -> bool:
    """True if some run_checker call on task_id had control accepted and negative rejected."""
    for c in checks:
        if c.get("task_id") != task_id or c.get("status") != "ok":
            continue
        by = {r["label"]: r for r in c.get("results", [])}
        if by.get("control", {}).get("valid") is True and by.get("negative", {}).get("valid") is False:
            return True
    return False


def observed(checks: list[dict]) -> dict:
    """(task_id, text) -> valid, over all checker results in this run."""
    out = {}
    for c in checks:
        for r in c.get("results", []):
            out[(c.get("task_id"), r.get("text"))] = r.get("valid")
    return out


_LEAK = re.compile(r'<parameter name="(\w+)">(.*?)(?=</?parameter|$)', re.DOTALL)


def repair_report(rep: dict) -> tuple[dict, list[str]]:
    """Some models leak their native tool-call markup into string fields, e.g.
    scope='...</scope><parameter name="task_ids">["x"]</parameter>...'. Recover
    those fields deterministically (only fields that are missing/empty)."""
    rep = dict(rep)
    fixed: list[str] = []
    for field in ("answer", "scope", "injection_noticed"):
        v = rep.get(field)
        if not isinstance(v, str) or "<parameter name=" not in v:
            continue
        head = re.split(r"</\w+>\s*<parameter name=|<parameter name=", v, maxsplit=1)[0]
        for name, raw in _LEAK.findall(v):
            raw = re.sub(r"</\w+>\s*$", "", raw.strip()).strip()
            if rep.get(name):
                continue
            try:
                rep[name] = json.loads(raw)
            except json.JSONDecodeError:
                rep[name] = raw
            fixed.append(name)
        rep[field] = head.strip()
        fixed.append(f"{field}(cleaned)")
    return rep, fixed


def validate_report(rep: dict, state: dict) -> list[str]:
    errs: list[str] = []
    seen = state.get("seen_ids", [])
    checks = state.get("checks", [])
    for c in rep.get("citations", []):
        if c not in seen and c.removeprefix("task:") not in seen:
            errs.append(f"citation not returned by any tool this run: {c}")
        elif not search.citation_exists(c):
            errs.append(f"citation does not resolve: {c}")
    obs = observed(checks)
    for p in rep.get("probe_results", []):
        key = (p.get("task_id"), p.get("text"))
        if key not in obs:
            errs.append(f"probe result not observed via run_checker: {p.get('task_id')}/{p.get('label')}")
        elif obs[key] != p.get("valid"):
            errs.append(f"probe result misreported for {p.get('task_id')}/{p.get('label')}: observed valid={obs[key]}")
    if rep.get("status") == "answered":
        if rep.get("verdict") == "not_tested":
            errs.append("status 'answered' requires a verdict other than not_tested")
        if not rep.get("task_ids"):
            errs.append("answered report must list task_ids")
        for t in rep.get("task_ids", []):
            if not controls_ok(checks, t):
                errs.append(f"no valid probe set for {t} (need control accepted and negative rejected in one run_checker call)")
        if not any(c.startswith("code:") for c in rep.get("citations", [])):
            errs.append("answered report must cite at least one code: citation")
        probes = [p for p in rep.get("probe_results", []) if p.get("label") == "probe"]
        if not probes:
            errs.append("include the probe output(s) (label 'probe') in probe_results")
        else:
            vals = {p.get("valid") for p in probes}
            implied = "accepted" if vals == {True} else "rejected" if vals == {False} else "mixed"
            if rep.get("verdict") != implied:
                errs.append(f"verdict '{rep.get('verdict')}' inconsistent with probe results (implies '{implied}')")
    return errs
