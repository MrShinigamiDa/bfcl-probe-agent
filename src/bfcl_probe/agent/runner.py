"""Run / resume an agent thread, handling interrupts (approval, clarification).

approval_policy:  ask (prompt the human in the terminal) | approve | deny
On a non-interactive run, an interrupt that needs a human leaves the thread
paused; `cli resume <thread>` continues it later from the checkpoint.
"""
from __future__ import annotations

import time
import uuid
from typing import Callable

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from bfcl_probe import config
from bfcl_probe.agent.graph import InjectedInterruption, build_graph
from bfcl_probe.agent.llm import make_llm
from bfcl_probe.agent.mcp_client import MCPTools
from bfcl_probe.tracing.tracer import Tracer, summarize

HumanFn = Callable[[dict], object]  # receives interrupt payload, returns resume value


def new_thread_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def _pending_interrupt(snapshot):
    for t in snapshot.tasks or []:
        for it in getattr(t, "interrupts", ()) or ():
            return it.value
    return None


async def run(question: str | None = None, *, thread_id: str | None = None, resume_value=None,
              approval_policy: str = "ask", human: HumanFn | None = None,
              fault_after_step: int | None = None, settings: config.Settings | None = None,
              llm=None) -> dict:
    s = settings or config.settings()
    is_new = question is not None
    thread_id = thread_id or new_thread_id()
    tracer = Tracer(thread_id)
    s.checkpoint_db.parent.mkdir(parents=True, exist_ok=True)
    fault = (s.fault_after_step if fault_after_step is None else fault_after_step) if is_new else 0
    cfg = {"configurable": {"thread_id": thread_id}, "recursion_limit": 4 * s.max_steps + 20}

    async with AsyncSqliteSaver.from_conn_string(str(s.checkpoint_db)) as saver, MCPTools() as mcp:
        graph = build_graph(mcp, llm or make_llm(s), s, tracer, saver, fault_after_step=fault)
        if is_new:
            tracer.log("run_start", question=question, model=s.model, temperature=s.temperature,
                       provider_order=s.provider_order, limits={"steps": s.max_steps, "cost": s.max_cost_usd,
                                                                "seconds": s.max_seconds})
            inp = {"messages": [HumanMessage(question)], "question": question, "thread_id": thread_id,
                   "steps": 0, "cost_usd": 0.0, "started_at": time.time(), "status": "running",
                   "seen_ids": [], "checks": [], "report_retries": 0, "nudges": 0}
        else:
            snap = await graph.aget_state(cfg)
            if not snap.values:
                return {"thread_id": thread_id, "status": "unknown_thread"}
            tracer.log("resume", kind="restart", next=list(snap.next))
            if not snap.next:
                return _result(thread_id, snap.values, tracer)
            pend = _pending_interrupt(snap)
            if pend is not None and resume_value is None:
                resume_value = _decide(pend, approval_policy, human)
                if resume_value is None:
                    return {**_result(thread_id, snap.values, tracer), "status": "paused", "interrupt": pend}
            inp = Command(resume=resume_value) if pend is not None else None

        while True:
            try:
                await graph.ainvoke(inp, cfg)
            except InjectedInterruption as e:
                tracer.log("interrupted", reason=str(e))
                snap = await graph.aget_state(cfg)
                return {**_result(thread_id, snap.values, tracer), "status": "interrupted", "error": str(e)}
            snap = await graph.aget_state(cfg)
            pend = _pending_interrupt(snap)
            if pend is None:
                return _result(thread_id, snap.values, tracer)
            tracer.log("interrupt", payload_type=pend.get("type"))
            value = _decide(pend, approval_policy, human)
            if value is None:
                status = "needs_clarification" if pend.get("type") == "clarify" else "paused"
                return {**_result(thread_id, snap.values, tracer), "status": status, "interrupt": pend}
            inp = Command(resume=value)


def _decide(pend: dict, policy: str, human: HumanFn | None):
    if pend.get("type") == "approval":
        if policy == "approve":
            return {"decision": "approved", "by": "policy:auto-approve"}
        if policy == "deny":
            return {"decision": "denied", "by": "policy:auto-deny", "note": "auto-denied"}
    return human(pend) if human else None


def _result(thread_id: str, values: dict, tracer: Tracer) -> dict:
    return {
        "thread_id": thread_id,
        "status": values.get("status"),
        "stop_reason": values.get("stop_reason"),
        "report": values.get("report"),
        "final_markdown": values.get("final_markdown"),
        "claim": values.get("claim"),
        "prediction": values.get("prediction"),
        "checks": values.get("checks", []),
        "seen_ids": values.get("seen_ids", []),
        "filed": values.get("filed"),
        "approval": values.get("approval"),
        "memory_id": values.get("memory_id"),
        "steps": values.get("steps", 0),
        "cost_usd": values.get("cost_usd", 0.0),
        "trace": str(tracer.path),
        "trace_summary": summarize(tracer.events()),
    }
