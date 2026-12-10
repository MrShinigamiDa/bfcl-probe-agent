"""Command-line interface.

  python -m bfcl_probe.cli build-corpus
  python -m bfcl_probe.cli ask "In parallel, does call order matter?" [--approve ask|approve|deny]
  python -m bfcl_probe.cli resume <thread_id>
  python -m bfcl_probe.cli show <thread_id>
  python -m bfcl_probe.cli baseline "question"
  python -m bfcl_probe.cli probe --task simple_python_0 --op add_arg [--params '{"name":"color"}']
  python -m bfcl_probe.cli check --task simple_python_0 --output '[calculate_triangle_area(base=10, height=5)]'
  python -m bfcl_probe.cli memory list | show ID | delete ID | correct ID --verdict ... --note ... | purge-stale
  python -m bfcl_probe.cli tracker list
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import warnings

warnings.filterwarnings("ignore")

from bfcl_probe import config  # noqa: E402


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _human_terminal(pend: dict):
    """Ask the human in the terminal. Returns resume value (None = leave paused)."""
    if not sys.stdin.isatty():
        return None
    print("\n" + "=" * 70)
    if pend["type"] == "approval":
        pl = pend["payload"]
        print("APPROVAL NEEDED: file finding to the shared issue tracker")
        print(f"  title: {pl['title']}\n  body:  {pl['body']}\n  evidence: {pl['evidence_ids']}")
        for p in pl["probes"]:
            print(f"  probe: {p['task_id']} {p['label']:9} valid={p['valid']}  {p['text'][:80]}")
        ans = input("Approve? [y/N] ").strip().lower()
        note = input("Note (optional): ").strip()
        return {"decision": "approved" if ans in {"y", "yes"} else "denied", "note": note, "by": "human:cli"}
    if pend["type"] == "clarify":
        print(f"The agent asks: {pend['question']}")
        ans = input("Your answer (empty = leave paused): ").strip()
        return ans or None
    return None


def _show_result(res: dict) -> None:
    if res.get("final_markdown"):
        print("\n" + res["final_markdown"])
    print("\n---")
    summ = {k: res.get(k) for k in ("thread_id", "status", "stop_reason", "memory_id", "steps", "cost_usd", "trace")}
    if res.get("interrupt"):
        summ["waiting_for"] = res["interrupt"]
        summ["resume_with"] = f"python -m bfcl_probe.cli resume {res['thread_id']}"
    if res.get("status") == "interrupted":
        summ["resume_with"] = f"python -m bfcl_probe.cli resume {res['thread_id']}"
    _print(summ)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bfcl_probe")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("build-corpus")

    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--approve", choices=["ask", "approve", "deny"], default="ask")
    a.add_argument("--thread")
    a.add_argument("--json", action="store_true")

    r = sub.add_parser("resume")
    r.add_argument("thread")
    r.add_argument("--approve", choices=["ask", "approve", "deny"], default="ask")
    r.add_argument("--answer", help="answer to a pending clarification question")

    sh = sub.add_parser("show")
    sh.add_argument("thread")

    b = sub.add_parser("baseline")
    b.add_argument("question")

    p = sub.add_parser("probe")
    p.add_argument("--task", required=True)
    p.add_argument("--op", required=True)
    p.add_argument("--params", default="{}")
    p.add_argument("--no-run", action="store_true")

    c = sub.add_parser("check")
    c.add_argument("--task", required=True)
    c.add_argument("--output", action="append", required=True, help="repeatable")

    m = sub.add_parser("memory")
    m.add_argument("action", choices=["list", "show", "delete", "correct", "purge-stale"])
    m.add_argument("id", nargs="?")
    m.add_argument("--verdict")
    m.add_argument("--scope")
    m.add_argument("--note")
    m.add_argument("--status", choices=["active", "retracted"])

    t = sub.add_parser("tracker")
    t.add_argument("action", choices=["list"])

    args = ap.parse_args(argv)

    if args.cmd == "build-corpus":
        from bfcl_probe.corpus.build import main as build
        from bfcl_probe.store import db

        man = build()
        con = db.connect()
        print(f"purged stale probe-cache rows: {db.cache_purge_stale(con, man['corpus_version'])}")
        return 0

    if args.cmd in {"ask", "resume"}:
        from bfcl_probe.agent import runner

        if args.cmd == "ask":
            res = asyncio.run(runner.run(args.question, thread_id=args.thread,
                                         approval_policy=args.approve, human=_human_terminal))
        else:
            res = asyncio.run(runner.run(None, thread_id=args.thread, approval_policy=args.approve,
                                         resume_value=args.answer, human=_human_terminal))
        if getattr(args, "json", False):
            _print(res)
        else:
            _show_result(res)
        return 0

    if args.cmd == "show":
        from bfcl_probe.agent import runner

        res = asyncio.run(runner.run(None, thread_id=args.thread, approval_policy="deny", human=lambda p: None))
        _show_result(res)
        return 0

    if args.cmd == "baseline":
        from bfcl_probe.baseline.single_call import run_baseline

        _print(run_baseline(args.question))
        return 0

    if args.cmd == "probe":
        from bfcl_probe.grader.checker import run_checker
        from bfcl_probe.grader.probes import make_probe

        pr = make_probe(args.task, args.op, json.loads(args.params))
        _print(pr)
        if "error" in pr or args.no_run:
            return 1 if "error" in pr else 0
        res = run_checker(args.task, [{"label": l, "text": pr[l]} for l in ("control", "probe", "negative")])
        for x in res["results"]:
            print(f"{x['label']:9} valid={x['valid']!s:5} status={x['status']:12} {x.get('error_type') or ''}")
        return 0

    if args.cmd == "check":
        from bfcl_probe.grader.checker import run_checker

        res = run_checker(args.task, [{"label": f"o{i}", "text": o} for i, o in enumerate(args.output)])
        _print(res)
        return 0

    if args.cmd == "memory":
        from bfcl_probe.corpus.build import corpus_version
        from bfcl_probe.store import db, memory

        con = db.connect()
        if args.action == "list":
            cv = corpus_version()
            for r in memory.list_all(con):
                stale = "" if r["corpus_version"] == cv else " [STALE]"
                print(f"{r['memory_id']}  {r['status']:9} {r['verdict']:9} {r['claim'][:70]}{stale}")
        elif args.action == "show":
            _print(memory.get(con, args.id))
        elif args.action == "delete":
            print("deleted" if memory.delete(con, args.id) else "not found")
        elif args.action == "correct":
            ok = memory.correct(con, args.id, verdict=args.verdict, scope=args.scope, note=args.note, status=args.status)
            print("updated" if ok else "not found / nothing to change")
        elif args.action == "purge-stale":
            print(f"purged {memory.purge_stale(con, corpus_version())} stale memories")
        return 0

    if args.cmd == "tracker":
        from bfcl_probe.store import db

        for r in db.list_issues(db.connect()):
            print(f"{r['issue_id']}  {r['title']}  (approval {r['approval_id']}, thread {r['thread_id']})")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
