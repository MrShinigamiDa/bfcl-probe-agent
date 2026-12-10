"""Agent state. Saved by the LangGraph checkpointer after every node."""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph import add_messages


def union(a: list, b: list) -> list:
    return a + [x for x in b if x not in a]


class AgentState(TypedDict, total=False):
    messages: Annotated[list, add_messages]
    question: str
    thread_id: str
    claim: dict | None
    prediction: dict | None
    seen_ids: Annotated[list[str], union]      # citation/task IDs returned by tools
    checks: Annotated[list[dict], operator.add]  # every run_checker result
    steps: int
    cost_usd: float
    started_at: float
    pending: dict | None        # special tool call awaiting approval/clarification
    approval: dict | None       # {approval_id, decision, note}
    filed: dict | None          # tracker result
    report: dict | None
    report_retries: int
    nudges: int
    status: str                 # running | done | stopped | needs_clarification | failed
    stop_reason: str
    final_markdown: str
    memory_id: str | None
    extra: dict[str, Any]
