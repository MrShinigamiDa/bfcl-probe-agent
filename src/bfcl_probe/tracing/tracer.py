"""Append-only JSONL trace per run: runs/<thread_id>/trace.jsonl

Event types: run_start, llm_call, tool_call, guard_block, interrupt, resume,
approval, report, stop, error. Every event has ts and thread_id.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from bfcl_probe import config


class Tracer:
    def __init__(self, thread_id: str, runs_dir: Path | None = None):
        self.thread_id = thread_id
        self.dir = Path(runs_dir or config.RUNS_DIR) / thread_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "trace.jsonl"

    def log(self, event: str, **data) -> None:
        rec = {"ts": round(time.time(), 3), "thread_id": self.thread_id, "event": event, **data}
        with open(self.path, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")

    def events(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]


def summarize(events: list[dict]) -> dict:
    llm = [e for e in events if e["event"] == "llm_call"]
    tools = [e for e in events if e["event"] == "tool_call"]
    return {
        "llm_calls": len(llm),
        "tool_calls": len(tools),
        "tokens_in": sum(e.get("tokens_in", 0) for e in llm),
        "tokens_out": sum(e.get("tokens_out", 0) for e in llm),
        "cost_usd": round(sum(e.get("cost_usd", 0.0) for e in llm), 6),
        "llm_seconds": round(sum(e.get("latency_s", 0.0) for e in llm), 2),
        "tool_seconds": round(sum(e.get("latency_s", 0.0) for e in tools), 2),
        "tools_used": sorted({e["tool"] for e in tools}),
        "wall_seconds": round(events[-1]["ts"] - events[0]["ts"], 2) if events else 0,
    }
