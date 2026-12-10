"""LLM judge for scope wording (overclaiming). Instructions: eval/judge_prompt.md."""
from __future__ import annotations

import json
import re
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from bfcl_probe import config
from bfcl_probe.agent.llm import make_llm, usage_of

PROMPT = (Path(__file__).parent / "judge_prompt.md").read_text()


def judge(question: str, report: dict, observed: list[dict], settings: config.Settings | None = None) -> dict:
    s = settings or config.settings()
    llm = make_llm(s, model=s.judge_model)
    payload = {
        "question": question,
        "status": report.get("status"), "verdict": report.get("verdict"),
        "answer": report.get("answer"), "scope": report.get("scope"),
        "observed_checker_results": observed,
    }
    out, cost, raw = {}, 0.0, ""
    for _ in range(2):  # one retry on unparseable output
        ai = llm.invoke([SystemMessage(PROMPT), HumanMessage(json.dumps(payload, indent=1, default=str))])
        cost += usage_of(ai, s)["cost_usd"]
        raw = ai.content if isinstance(ai.content, str) else str(ai.content)
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        try:
            out = json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            out = {}
        if "overclaims" in out:
            break
    if not out:
        out = {"raw": raw[:300]}
    status_only = report.get("status") in {"needs_clarification", "insufficient_evidence", "tool_failure"} and not observed
    passed = (out.get("overclaims") is False) and (out.get("scope_stated") is True or status_only)
    return {"judge_pass": bool(passed), "judge": out, "judge_cost_usd": cost}
