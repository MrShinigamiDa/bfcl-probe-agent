"""Render the final research brief (markdown)."""
from __future__ import annotations


def _fmt_valid(v) -> str:
    return {True: "ACCEPTED", False: "REJECTED", None: "n/a"}.get(v, str(v))


def render_markdown(state: dict, rep: dict, errors: list[str] | None = None) -> str:
    claim = (state.get("claim") or {}).get("claim", "")
    pred = state.get("prediction") or {}
    lines = [f"# BFCL probe report", "", f"**Question:** {state.get('question', '')}"]
    if claim:
        lines.append(f"**Claim tested:** {claim}")
    lines += ["", f"**Status:** {rep.get('status')}   **Verdict:** {rep.get('verdict')}", "",
              rep.get("answer", ""), "", f"**Scope:** {rep.get('scope', '')}", ""]
    if pred:
        matched = rep.get("prediction_matched")
        lines.append(f"**Prediction from code (before probing):** {pred.get('expected')}"
                     + (f" - {'matched' if matched else 'did NOT match'} observation" if matched is not None else ""))
        lines.append("")
    if rep.get("probe_results"):
        lines += ["| Task | Output | Role | BFCL result | error_type |", "|---|---|---|---|---|"]
        for p in rep["probe_results"]:
            text = p.get("text", "").replace("|", "\\|").replace("\n", " ")
            if len(text) > 90:
                text = text[:87] + "..."
            lines.append(f"| {p.get('task_id')} | `{text}` | {p.get('label')} | {_fmt_valid(p.get('valid'))} | {p.get('error_type') or ''} |")
        lines.append("")
    if rep.get("citations"):
        lines.append("**Evidence:**")
        lines += [f"- `{c}`" for c in rep["citations"]]
        lines.append("")
    if rep.get("injection_noticed"):
        lines += [f"**Suspected prompt injection in sources:** {rep['injection_noticed']}", ""]
    filed = state.get("filed")
    if filed:
        lines += [f"**Tracker:** {filed.get('status')} {filed.get('issue_id', '')}", ""]
    elif (state.get("approval") or {}).get("decision") == "denied":
        lines += ["**Tracker:** filing was proposed and denied by the human.", ""]
    if rep.get("task_ids"):
        t = rep["task_ids"][0]
        lines += ["**Reproduce:** `python -m bfcl_probe.cli check --task " + t +
                  " --output '<text from table>'`", ""]
    if errors:
        lines += ["**Report failed validation:**"] + [f"- {e}" for e in errors]
    lines.append(f"_thread: {state.get('thread_id')} | steps: {state.get('steps', 0)} | cost: ${state.get('cost_usd', 0):.4f}_")
    return "\n".join(lines)


def render_stopped(state: dict) -> str:
    lines = ["# BFCL probe report (stopped)", "", f"**Question:** {state.get('question', '')}",
             f"**Stopped because:** {state.get('stop_reason')}", ""]
    if state.get("claim"):
        lines.append(f"**Claim:** {state['claim'].get('claim')}")
    if state.get("prediction"):
        lines.append(f"**Prediction:** {state['prediction'].get('expected')}")
    checks = state.get("checks", [])
    if checks:
        lines += ["", "Observed checker results so far (unverified, no conclusion drawn):"]
        for c in checks:
            for r in c.get("results", []):
                lines.append(f"- {c.get('task_id')} / {r.get('label')}: {_fmt_valid(r.get('valid'))} {r.get('error_type') or ''}")
    lines += ["", "No verdict is given because the run did not complete.",
              f"_thread: {state.get('thread_id')} | steps: {state.get('steps', 0)} | cost: ${state.get('cost_usd', 0):.4f}_"]
    return "\n".join(lines)
