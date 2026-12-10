"""Memory of verified findings.

Memory rule
  * WHAT is saved: only findings from a validated final report whose probe set
    had both controls behave as expected (positive control accepted, negative
    control rejected). Unverified answers, clarifications and stopped runs are
    never saved.
  * KEY: corpus_version (hash of vendored BFCL code+data and raw docs). Entries
    from another corpus version are treated as stale: recall() hides them and
    `memory purge-stale` deletes them.
  * USE: the agent may recall findings as *leads* (which task/mutation to try),
    but must still re-run the checker before reporting (probe cache makes that
    cheap). Recalled text is shown as untrusted data.
  * USER CONTROL: `memory list | show | correct | delete | purge-stale` in the CLI.
"""
from __future__ import annotations

import json
import time

from bfcl_probe.corpus.search import tokenize
from bfcl_probe.store import db


def save_finding(con, *, corpus_version: str, question: str, claim: str, verdict: str,
                 scope: str, task_ids: list, citations: list, probes: list, thread_id: str) -> str:
    mid = db.new_id("mem")
    now = time.time()
    con.execute(
        "INSERT INTO memory (memory_id, corpus_version, question, claim, verdict, scope, task_ids_json, "
        "citations_json, probes_json, source_thread, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (mid, corpus_version, question, claim, verdict, scope, json.dumps(task_ids),
         json.dumps(citations), json.dumps(probes), thread_id, now, now),
    )
    con.commit()
    return mid


def _row(r) -> dict:
    d = dict(r)
    for k in ("task_ids_json", "citations_json", "probes_json"):
        d[k.removesuffix("_json")] = json.loads(d.pop(k) or "[]")
    return d


def recall(con, query: str, corpus_version: str, k: int = 3) -> list[dict]:
    rows = [_row(r) for r in con.execute(
        "SELECT * FROM memory WHERE status='active' AND corpus_version=?", (corpus_version,))]
    q = set(tokenize(query))
    scored = []
    for r in rows:
        overlap = len(q & set(tokenize(f"{r['question']} {r['claim']} {r['scope']}")))
        if overlap:
            scored.append((overlap, r))
    scored.sort(key=lambda x: -x[0])
    return [
        {"memory_id": r["memory_id"], "claim": r["claim"], "verdict": r["verdict"], "scope": r["scope"],
         "task_ids": r["task_ids"], "citations": r["citations"], "note": r.get("note")}
        for _, r in scored[:k]
    ]


def list_all(con) -> list[dict]:
    return [_row(r) for r in con.execute("SELECT * FROM memory ORDER BY created_at")]


def get(con, memory_id: str) -> dict | None:
    r = con.execute("SELECT * FROM memory WHERE memory_id=?", (memory_id,)).fetchone()
    return _row(r) if r else None


def delete(con, memory_id: str) -> bool:
    cur = con.execute("DELETE FROM memory WHERE memory_id=?", (memory_id,))
    con.commit()
    return cur.rowcount > 0


def correct(con, memory_id: str, *, verdict: str | None = None, scope: str | None = None,
            note: str | None = None, status: str | None = None) -> bool:
    sets, vals = [], []
    for col, v in (("verdict", verdict), ("scope", scope), ("note", note), ("status", status)):
        if v is not None:
            sets.append(f"{col}=?")
            vals.append(v)
    if not sets:
        return False
    sets.append("updated_at=?")
    vals += [time.time(), memory_id]
    cur = con.execute(f"UPDATE memory SET {', '.join(sets)} WHERE memory_id=?", vals)
    con.commit()
    return cur.rowcount > 0


def purge_stale(con, corpus_version: str) -> int:
    cur = con.execute("DELETE FROM memory WHERE corpus_version != ?", (corpus_version,))
    con.commit()
    return cur.rowcount
