"""SQLite application database (separate from LangGraph's checkpoint DB).

Tables
  probe_cache  (corpus_version, task_id, output_hash) -> checker result
  approvals    human decisions on proposed side-effecting actions
  tracker      simulated issue tracker (the external write the agent can make)
  memory       remembered findings (see memory.py for the rule)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

from bfcl_probe import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS probe_cache (
  corpus_version TEXT, task_id TEXT, output_hash TEXT, output_text TEXT,
  result_json TEXT, created_at REAL,
  PRIMARY KEY (corpus_version, task_id, output_hash)
);
CREATE TABLE IF NOT EXISTS approvals (
  approval_id TEXT PRIMARY KEY, thread_id TEXT, action TEXT, payload_hash TEXT,
  payload_json TEXT, decision TEXT, decided_by TEXT, note TEXT, decided_at REAL,
  used INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tracker (
  issue_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE, thread_id TEXT,
  title TEXT, body TEXT, evidence_json TEXT, probes_json TEXT,
  approval_id TEXT, corpus_version TEXT, created_at REAL
);
CREATE TABLE IF NOT EXISTS memory (
  memory_id TEXT PRIMARY KEY, corpus_version TEXT, question TEXT, claim TEXT,
  verdict TEXT, scope TEXT, task_ids_json TEXT, citations_json TEXT,
  probes_json TEXT, source_thread TEXT, status TEXT DEFAULT 'active',
  note TEXT, created_at REAL, updated_at REAL
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or config.settings().app_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def sha(obj) -> str:
    data = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True, default=str)
    return hashlib.sha256(data.encode()).hexdigest()[:24]


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


# ---------------------------------------------------------------- probe cache

def cache_get(con, corpus_version: str, task_id: str, text: str) -> dict | None:
    row = con.execute(
        "SELECT result_json FROM probe_cache WHERE corpus_version=? AND task_id=? AND output_hash=?",
        (corpus_version, task_id, sha(text)),
    ).fetchone()
    return json.loads(row["result_json"]) if row else None


def cache_put(con, corpus_version: str, task_id: str, text: str, result: dict) -> None:
    con.execute(
        "INSERT OR REPLACE INTO probe_cache VALUES (?,?,?,?,?,?)",
        (corpus_version, task_id, sha(text), text, json.dumps(result), time.time()),
    )
    con.commit()


def cache_purge_stale(con, corpus_version: str) -> int:
    cur = con.execute("DELETE FROM probe_cache WHERE corpus_version != ?", (corpus_version,))
    con.commit()
    return cur.rowcount


# ---------------------------------------------------------------- approvals

def record_approval(con, thread_id: str, action: str, payload: dict, decision: str,
                    decided_by: str = "human", note: str = "") -> str:
    aid = new_id("appr")
    con.execute(
        "INSERT INTO approvals (approval_id, thread_id, action, payload_hash, payload_json, decision, decided_by, note, decided_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (aid, thread_id, action, sha(payload), json.dumps(payload, default=str), decision, decided_by, note, time.time()),
    )
    con.commit()
    return aid


def check_approval(con, approval_id: str, action: str, payload: dict) -> str | None:
    """Return None if the approval is valid for exactly this payload, else a reason."""
    row = con.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
    if not row:
        return "no such approval_id"
    if row["action"] != action:
        return "approval is for a different action"
    if row["decision"] != "approved":
        return f"approval decision was '{row['decision']}'"
    if row["payload_hash"] != sha(payload):
        return "payload differs from what the human approved"
    return None


# ---------------------------------------------------------------- tracker

def file_issue(con, *, idempotency_key: str, thread_id: str, title: str, body: str,
               evidence: list, probes: list, approval_id: str, corpus_version: str) -> tuple[str, bool]:
    """Insert an issue once. Returns (issue_id, created_now)."""
    row = con.execute("SELECT issue_id FROM tracker WHERE idempotency_key=?", (idempotency_key,)).fetchone()
    if row:
        return row["issue_id"], False
    iid = new_id("ISSUE")
    con.execute(
        "INSERT INTO tracker VALUES (?,?,?,?,?,?,?,?,?,?)",
        (iid, idempotency_key, thread_id, title, body, json.dumps(evidence), json.dumps(probes),
         approval_id, corpus_version, time.time()),
    )
    con.execute("UPDATE approvals SET used=1 WHERE approval_id=?", (approval_id,))
    con.commit()
    return iid, True


def list_issues(con) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM tracker ORDER BY created_at")]
