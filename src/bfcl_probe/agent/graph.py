"""LangGraph agent: model <-> tools loop with approval, clarification, report
validation, and limits.

    START -> agent -> tools -> agent ...           (normal loop)
                 \-> nudge -> agent                 (model answered without a tool call)
                 \-> stop -> END                    (step / cost / time limit)
             tools -> approval -> file -> agent     (propose_finding; interrupt for human)
             tools -> clarify -> agent              (ask_user; interrupt for user)
             tools -> finalize -> END | agent       (submit_report; validated)

External side effects happen only in `file`, after a recorded human approval,
and are idempotent, so resuming a thread never repeats them.
"""
from __future__ import annotations

import time

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from bfcl_probe.agent import guards
from bfcl_probe.agent.llm import server_side_tool_use, usage_of
from bfcl_probe.agent.prompts import LOCAL_TOOLS, LOCAL_TOOL_NAMES, SYSTEM_PROMPT, wrap_untrusted
from bfcl_probe.agent.report import render_markdown, render_stopped
from bfcl_probe.agent.state import AgentState
from bfcl_probe.corpus.build import corpus_version
from bfcl_probe.store import db, memory

SPECIAL = {"ask_user": "clarify", "propose_finding": "approval", "submit_report": "finalize"}


class InjectedInterruption(RuntimeError):
    """Raised by the FAULT_AFTER_STEP switch to simulate a crash mid-run."""


def _last_ai(state) -> AIMessage | None:
    for m in reversed(state["messages"]):
        if isinstance(m, AIMessage):
            return m
    return None


def build_graph(mcp, llm, settings, tracer, checkpointer, fault_after_step: int = 0):
    session_started = time.time()
    tool_schemas = mcp.schemas + LOCAL_TOOLS
    model = llm.bind_tools(tool_schemas)

    # ------------------------------------------------------------- agent
    async def agent(state: AgentState):
        reason = guards.limit_reason(state, settings, session_started)
        if reason:
            return {"status": "stopped", "stop_reason": reason}
        t0 = time.time()
        msgs = [SystemMessage(SYSTEM_PROMPT)] + state["messages"]
        try:
            ai = await model.ainvoke(msgs)
        except Exception as e:  # provider/network failure after client retries
            tracer.log("error", where="llm", error=str(e)[:500])
            return {"status": "stopped", "stop_reason": f"model call failed: {type(e).__name__}: {str(e)[:200]}"}
        u = usage_of(ai, settings)
        sst = server_side_tool_use(ai)
        if sst:  # provider ran its own tools: record it; such content is not citable evidence
            tracer.log("guard_block", tool="server_side", reason=f"provider-side tool use detected: {sst}")
        tracer.log("llm_call", step=state.get("steps", 0) + 1, latency_s=round(time.time() - t0, 2),
                   tool_calls=[tc["name"] for tc in ai.tool_calls], text=(ai.content or "")[:300]
                   if isinstance(ai.content, str) else "", **u)
        return {"messages": [ai], "steps": state.get("steps", 0) + 1,
                "cost_usd": state.get("cost_usd", 0.0) + u["cost_usd"]}

    def route_agent(state: AgentState):
        if state.get("status") == "stopped":
            return "stop"
        ai = _last_ai(state)
        return "tools" if ai and ai.tool_calls else "nudge"

    async def nudge(state: AgentState):
        n = state.get("nudges", 0) + 1
        if n > 2:
            return {"status": "stopped", "stop_reason": "model stopped calling tools without submitting a report", "nudges": n}
        return {"nudges": n, "messages": [HumanMessage(
            "Continue the workflow using tools. When done, you must call submit_report.")]}

    def route_nudge(state: AgentState):
        return "stop" if state.get("status") == "stopped" else "agent"

    # ------------------------------------------------------------- tools
    async def tools(state: AgentState):
        ai = _last_ai(state)
        out_msgs, new_ids, new_checks = [], set(), []
        upd: dict = {}
        pending = None
        view = dict(state)  # reflect claim/prediction recorded earlier in this same turn

        for tc in ai.tool_calls:
            name, args, tid = tc["name"], tc.get("args") or {}, tc["id"]
            t0 = time.time()

            if name in SPECIAL:
                if pending is None:
                    pending = {"kind": SPECIAL[name], "tool_call_id": tid, "args": args}
                else:
                    out_msgs.append(ToolMessage("Only one of ask_user / propose_finding / submit_report per turn.",
                                                tool_call_id=tid))
                continue

            if name == "record_claim":
                upd["claim"] = view["claim"] = args
                out_msgs.append(ToolMessage("Claim recorded.", tool_call_id=tid))
                tracer.log("tool_call", tool=name, args=args, latency_s=0, status="ok")
                continue

            if name == "record_prediction":
                err = guards.check_prediction(args, list(state.get("seen_ids", [])) + list(new_ids))
                if err:
                    tracer.log("guard_block", tool=name, reason=err)
                    out_msgs.append(ToolMessage(err, tool_call_id=tid))
                else:
                    upd["prediction"] = view["prediction"] = args
                    out_msgs.append(ToolMessage("Prediction recorded. You may now select tasks and probe.", tool_call_id=tid))
                    tracer.log("tool_call", tool=name, args=args, latency_s=0, status="ok")
                continue

            if name not in mcp.names or name in LOCAL_TOOL_NAMES:
                out_msgs.append(ToolMessage(f"Unknown tool '{name}'.", tool_call_id=tid))
                continue

            block = guards.check_tool_allowed(name, view)
            if block:
                tracer.log("guard_block", tool=name, reason=block)
                out_msgs.append(ToolMessage(block, tool_call_id=tid))
                continue

            result = await mcp.call(name, args)
            new_ids |= guards.collect_ids(result)
            if name == "run_checker" and isinstance(result, dict) and "results" in result:
                new_checks.append(result)
            tracer.log("tool_call", tool=name, args=args, latency_s=round(time.time() - t0, 2),
                       status=result.get("status", "ok") if isinstance(result, dict) else "ok",
                       result_preview=str(result)[:400])
            out_msgs.append(ToolMessage(wrap_untrusted(name, result), tool_call_id=tid))

        if fault_after_step and state.get("steps", 0) >= fault_after_step:
            tracer.log("error", where="fault_injection", error=f"FAULT_AFTER_STEP={fault_after_step}")
            raise InjectedInterruption(f"injected interruption after step {state.get('steps')}")

        upd.update({"messages": out_msgs, "seen_ids": sorted(new_ids), "checks": new_checks, "pending": pending})
        return upd

    def route_tools(state: AgentState):
        p = state.get("pending")
        return p["kind"] if p else "agent"

    # ------------------------------------------------------------- approval
    async def approval(state: AgentState):
        p = state["pending"]
        a = p["args"]
        seen = set(state.get("seen_ids", []))
        bad = [e for e in a.get("evidence_ids", []) if e not in seen]
        tasks_ok = [t for t in a.get("task_ids", []) if guards.controls_ok(state.get("checks", []), t)]
        if bad or not tasks_ok:
            msg = (f"propose_finding rejected before approval: unknown evidence IDs {bad}" if bad else
                   "propose_finding rejected: no task in task_ids has a valid probe set (controls).")
            return {"pending": None, "messages": [ToolMessage(msg, tool_call_id=p["tool_call_id"])]}
        probes = [
            {"task_id": c["task_id"], "label": r["label"], "text": r["text"], "valid": r["valid"]}
            for c in state.get("checks", []) if c["task_id"] in tasks_ok for r in c["results"]
        ]
        payload = {"title": a["title"], "body": a["body"], "evidence_ids": a["evidence_ids"], "probes": probes}

        decision = interrupt({"type": "approval", "action": "file_finding", "payload": payload})
        # ---- below runs only after the human answered (resume)
        if isinstance(decision, str):
            decision = {"decision": decision}
        dec = "approved" if str(decision.get("decision", "")).lower() in {"approved", "approve", "y", "yes"} else "denied"
        con = db.connect()
        aid = db.record_approval(con, state["thread_id"], "file_finding", payload, dec,
                                 decided_by=decision.get("by", "human"), note=decision.get("note", ""))
        con.close()
        tracer.log("approval", approval_id=aid, decision=dec, note=decision.get("note", ""))
        if dec == "approved":
            return {"approval": {"approval_id": aid, "decision": dec},
                    "pending": {**p, "payload": payload, "approval_id": aid}}
        return {"approval": {"approval_id": aid, "decision": dec}, "pending": None,
                "messages": [ToolMessage(
                    f"Human DENIED filing this finding (note: {decision.get('note', '') or 'none'}). "
                    "Do not propose it again. Continue and call submit_report.",
                    tool_call_id=p["tool_call_id"])]}

    def route_approval(state: AgentState):
        p = state.get("pending")
        return "file" if p and p.get("approval_id") else "agent"

    async def file(state: AgentState):
        p = state["pending"]
        pl = p["payload"]
        res = await mcp.call("file_finding", {**pl, "approval_id": p["approval_id"], "thread_id": state["thread_id"]})
        tracer.log("tool_call", tool="file_finding", args={"title": pl["title"]}, latency_s=0,
                   status=res.get("status"), result_preview=str(res)[:300])
        return {"filed": res, "pending": None,
                "messages": [ToolMessage(wrap_untrusted("file_finding", res), tool_call_id=p["tool_call_id"])]}

    # ------------------------------------------------------------- clarify
    async def clarify(state: AgentState):
        p = state["pending"]
        answer = interrupt({"type": "clarify", "question": p["args"].get("question", "")})
        tracer.log("resume", kind="clarify", answer=str(answer)[:300])
        return {"pending": None, "messages": [ToolMessage(f"User answered: {answer}", tool_call_id=p["tool_call_id"])]}

    # ------------------------------------------------------------- finalize
    async def finalize(state: AgentState):
        p = state["pending"]
        rep, repaired = (p["args"], []) if settings.disable_repair else guards.repair_report(p["args"])
        if repaired:
            tracer.log("repair", tool="submit_report", fields=repaired)
        errs = guards.validate_report(rep, state)
        if errs:
            n = state.get("report_retries", 0) + 1
            tracer.log("guard_block", tool="submit_report", reason=errs, retry=n)
            if n > settings.max_report_retries:
                md = render_markdown(state, rep, errors=errs)
                return {"status": "failed", "stop_reason": "report failed validation", "report": rep,
                        "report_retries": n, "pending": None, "final_markdown": md}
            return {"report_retries": n, "pending": None, "messages": [ToolMessage(
                "Report rejected by validator. Fix these and call submit_report again:\n- " + "\n- ".join(errs),
                tool_call_id=p["tool_call_id"])]}
        mem_id = None
        if rep.get("status") == "answered" and all(guards.controls_ok(state.get("checks", []), t) for t in rep.get("task_ids", [])):
            con = db.connect()
            mem_id = memory.save_finding(
                con, corpus_version=corpus_version(), question=state["question"],
                claim=(state.get("claim") or {}).get("claim", ""), verdict=rep["verdict"], scope=rep.get("scope", ""),
                task_ids=rep["task_ids"], citations=rep["citations"], probes=rep["probe_results"],
                thread_id=state["thread_id"])
            con.close()
        md = render_markdown(state, rep)
        tracer.log("report", status=rep.get("status"), verdict=rep.get("verdict"), memory_id=mem_id)
        return {"status": "done", "report": rep, "pending": None, "final_markdown": md, "memory_id": mem_id,
                "messages": [ToolMessage("Report accepted.", tool_call_id=p["tool_call_id"])]}

    def route_finalize(state: AgentState):
        return END if state.get("status") in {"done", "failed"} else "agent"

    async def stop(state: AgentState):
        tracer.log("stop", reason=state.get("stop_reason"))
        return {"status": "stopped", "final_markdown": render_stopped(state)}

    g = StateGraph(AgentState)
    for name, fn in [("agent", agent), ("nudge", nudge), ("tools", tools), ("approval", approval),
                     ("file", file), ("clarify", clarify), ("finalize", finalize), ("stop", stop)]:
        g.add_node(name, fn)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route_agent, ["tools", "nudge", "stop"])
    g.add_conditional_edges("nudge", route_nudge, ["agent", "stop"])
    g.add_conditional_edges("tools", route_tools, ["agent", "approval", "clarify", "finalize"])
    g.add_conditional_edges("approval", route_approval, ["file", "agent"])
    g.add_edge("file", "agent")
    g.add_edge("clarify", "agent")
    g.add_conditional_edges("finalize", route_finalize, [END, "agent"])
    g.add_edge("stop", END)
    return g.compile(checkpointer=checkpointer)
