"""Offline tests of the agent graph with a scripted fake LLM (real MCP server, real checker)."""
import asyncio

from fake_llm import FakeLLM, call, happy_script

from bfcl_probe.agent import runner
from bfcl_probe.store import db, memory


def run(*a, **k):
    return asyncio.run(runner.run(*a, **k))


def test_happy_path_with_approval():
    llm = FakeLLM(happy_script())
    res = run("Is an extra argument penalized?", approval_policy="approve", llm=llm)
    assert res["status"] == "done", res.get("final_markdown")
    assert res["report"]["verdict"] == "rejected"
    assert res["filed"]["status"] == "filed"
    assert res["memory_id"]
    con = db.connect()
    assert len(db.list_issues(con)) == 1
    assert len(memory.list_all(con)) == 1


def test_denied_approval_files_nothing():
    res = run("Is an extra argument penalized?", approval_policy="deny", llm=FakeLLM(happy_script()))
    assert res["status"] == "done"
    assert res["approval"]["decision"] == "denied"
    assert not res["filed"]
    assert db.list_issues(db.connect()) == []


def test_pause_for_approval_then_resume():
    llm = FakeLLM(happy_script())
    res = run("Is an extra argument penalized?", approval_policy="ask", human=None, llm=llm)
    assert res["status"] == "paused" and res["interrupt"]["type"] == "approval"
    assert db.list_issues(db.connect()) == []
    res2 = run(None, thread_id=res["thread_id"], resume_value={"decision": "approved"}, llm=llm)
    assert res2["status"] == "done"
    # Resuming the finished thread again must not file twice.
    res3 = run(None, thread_id=res["thread_id"], approval_policy="approve", llm=llm)
    assert res3["status"] == "done"
    assert len(db.list_issues(db.connect())) == 1


def test_interruption_and_resume(monkeypatch):
    llm = FakeLLM(happy_script())
    res = run("Is an extra argument penalized?", approval_policy="approve", llm=llm, fault_after_step=5)
    assert res["status"] == "interrupted"
    res2 = run(None, thread_id=res["thread_id"], approval_policy="approve", llm=llm)
    assert res2["status"] == "done"
    assert len(db.list_issues(db.connect())) == 1


def test_probe_blocked_before_prediction():
    steps = [call("record_claim", {"claim": "c", "variation": "v", "category": "simple_python"}),
             call("run_checker", {"task_id": "simple_python_0", "outputs": [{"label": "a", "text": "x"}]}),
             call("submit_report", {"status": "insufficient_evidence", "verdict": "not_tested", "answer": "a",
                                    "scope": "s", "task_ids": [], "citations": [], "probe_results": []})]
    llm = FakeLLM(steps)
    res = run("q", llm=llm, approval_policy="deny")
    assert res["status"] == "done"
    blocked = [m for m in llm.seen_messages[2] if getattr(m, "content", "").startswith("Blocked")]
    assert blocked


def test_fabricated_citation_rejected():
    bad = {"status": "insufficient_evidence", "verdict": "not_tested", "answer": "a", "scope": "s",
           "task_ids": [], "citations": ["code:bfcl_eval/fake.py:f:L1-L2"], "probe_results": []}
    llm = FakeLLM([call("submit_report", bad)] * 4)
    res = run("q", llm=llm, approval_policy="deny")
    assert res["status"] == "failed"


def test_clarification_pauses():
    llm = FakeLLM([call("ask_user", {"question": "Which behavior do you mean?"})])
    res = run("Is BFCL reliable?", llm=llm, human=None)
    assert res["status"] == "needs_clarification"
    assert res["interrupt"]["question"].startswith("Which")


def test_step_limit(monkeypatch):
    monkeypatch.setenv("MAX_STEPS", "3")
    llm = FakeLLM([call("search_docs", {"query": "parallel"})] * 10)
    res = run("q", llm=llm)
    assert res["status"] == "stopped" and "step limit" in res["stop_reason"]
