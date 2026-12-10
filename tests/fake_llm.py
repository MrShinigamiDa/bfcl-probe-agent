"""A scripted stand-in for the chat model, so graph/guards/approval/resume can be
tested offline for free. Each script step is a function(messages) -> AIMessage."""
from __future__ import annotations

import json
import re
import uuid

from langchain_core.messages import AIMessage, ToolMessage


def call(name: str, args: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call_" + uuid.uuid4().hex[:8], "type": "tool_call"}])


def text(t: str) -> AIMessage:
    return AIMessage(content=t)


def last_tool_json(messages, tool: str | None = None) -> dict:
    for m in reversed(messages):
        if isinstance(m, ToolMessage) and "<untrusted_tool_result" in m.content:
            if tool and f'tool="{tool}"' not in m.content:
                continue
            body = re.search(r">\n(.*)\n</untrusted_tool_result>", m.content, re.DOTALL).group(1)
            return json.loads(body)
    raise AssertionError(f"no tool result for {tool}")


class FakeLLM:
    def __init__(self, steps):
        self.steps = list(steps)
        self.i = 0
        self.seen_messages = []

    def bind_tools(self, tools):
        self.tools = tools
        return self

    async def ainvoke(self, messages):
        self.seen_messages.append(messages)
        if self.i >= len(self.steps):
            return text("(script exhausted)")
        step = self.steps[self.i]
        self.i += 1
        return step(messages) if callable(step) else step


# ---------------------------------------------------------------- a full happy-path script

def happy_script(task="simple_python_0", op="add_arg", propose=True):
    def predict(msgs):
        r = last_tool_json(msgs, "search_code")
        return call("record_prediction", {"expected": "rejected", "reasoning": "unexpected params rejected",
                                          "citation_ids": [r["results"][0]["citation_id"]]})

    def run(msgs):
        p = last_tool_json(msgs, "make_probe")
        return call("run_checker", {"task_id": task, "outputs": [
            {"label": l, "text": p[l]} for l in ("control", "probe", "negative")]})

    def code_cite(msgs):
        return last_tool_json(msgs, "search_code")["results"][0]["citation_id"]

    def propose_step(msgs):
        return call("propose_finding", {"title": f"{task}: extra arg rejected", "body": "verified",
                                        "evidence_ids": [code_cite(msgs)], "task_ids": [task]})

    def report(msgs):
        r = last_tool_json(msgs, "run_checker")
        probes = [{"task_id": task, "label": x["label"], "text": x["text"], "valid": x["valid"],
                   "error_type": x["error_type"]} for x in r["results"]]
        pv = next(x["valid"] for x in r["results"] if x["label"] == "probe")
        return call("submit_report", {
            "status": "answered", "verdict": "accepted" if pv else "rejected",
            "answer": "For the task tested, the checker rejected the extra argument.",
            "scope": f"One task ({task}).", "task_ids": [task],
            "citations": [code_cite(msgs)], "probe_results": probes, "prediction_matched": True})

    steps = [
        call("record_claim", {"claim": "extra undefined argument is rejected", "variation": "extra arg",
                              "category": "simple_python"}),
        call("search_code", {"query": "unexpected parameter"}),
        predict,
        call("make_probe", {"task_id": task, "operator": op, "params": {}}),
        run,
    ]
    if propose:
        steps.append(propose_step)
    steps.append(report)
    return steps
