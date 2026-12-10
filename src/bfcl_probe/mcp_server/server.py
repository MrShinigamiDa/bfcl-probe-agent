"""MCP server "bfcl-lab": research + probing tools over a pinned BFCL copy.

Run standalone (stdio):  python -m bfcl_probe.mcp_server.server
The agent starts it automatically as a subprocess.
"""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

from fastmcp import FastMCP  # noqa: E402

from bfcl_probe.corpus import search  # noqa: E402
from bfcl_probe.corpus.build import corpus_version  # noqa: E402
from bfcl_probe.grader import checker, probes  # noqa: E402
from bfcl_probe.store import db, memory  # noqa: E402

mcp = FastMCP("bfcl-lab")


@mcp.tool
def search_docs(query: str, k: int = 5) -> dict:
    """Keyword search over BFCL documentation (README, test categories, changelog,
    data README, and any paper/blog text in corpus/raw). Returns passages with citation IDs."""
    return {"results": search.search_docs(query, max(1, min(k, 10)))}


@mcp.tool
def search_code(query: str, k: int = 8) -> dict:
    """Keyword search over functions in BFCL's evaluation code (checker, runner, decoders).
    Returns symbol names, file/line ranges, matching lines, and citation IDs."""
    return {"results": search.search_code(query, max(1, min(k, 15)))}


@mcp.tool
def read_source(symbol: str | None = None, path: str | None = None,
                start: int | None = None, end: int | None = None) -> dict:
    """Read exact source from the vendored BFCL copy, by function name (e.g.
    'simple_function_checker') or by path relative to vendor/bfcl plus a line range."""
    return search.read_source(symbol=symbol, path=path, start=start, end=end)


@mcp.tool
def find_tasks(category: str | None = None, query: str = "", filters: dict | None = None, k: int = 8) -> dict:
    """Find candidate BFCL tasks. category: one of simple_python, multiple, parallel,
    parallel_multiple, irrelevance, live_simple, live_multiple, live_parallel,
    live_parallel_multiple, live_irrelevance, live_relevance.
    filters (all optional): min_calls, max_calls, has_optional, has_optional_schema,
    has_multiple_accepted_values, param_type (e.g. 'float'), has_string_param,
    min_functions_available, dotted_function_name, distinct_functions_min."""
    return search.find_tasks(category=category, query=query, filters=filters, k=max(1, min(k, 20)))


@mcp.tool
def get_task(task_id: str) -> dict:
    """Full task: user question, function schemas, and BFCL's official answer key."""
    return search.task_view(task_id)


@mcp.tool
def list_probe_operators() -> dict:
    """List the mutation operators make_probe supports and their parameters."""
    return {"operators": probes.OPERATORS}


@mcp.tool
def make_probe(task_id: str, operator: str, params: dict | None = None) -> dict:
    """Build a positive control (from the answer key), a probe that differs from it by
    one change, and a negative control (a clearly wrong value), plus a structural diff.
    Does not grade anything - pass the three texts to run_checker."""
    return probes.make_probe(task_id, operator, params or {})


@mcp.tool
def run_checker(task_id: str, outputs: list[dict]) -> dict:
    """Grade model-output strings with BFCL's own, unmodified checker against the
    official answer key for task_id. outputs: [{"label": "control", "text": "[f(a=1)]"}, ...]
    (max 6). Returns per-output status (ok | parse_error | timeout | checker_error),
    valid (BFCL's verdict), and BFCL's error_type/error."""
    return checker.run_checker(task_id, outputs)


@mcp.tool
def recall_findings(query: str) -> dict:
    """Recall previously verified findings for the current corpus version. Treat them as
    leads only; re-run the checker before reporting."""
    con = db.connect()
    try:
        return {"corpus_version": corpus_version(), "findings": memory.recall(con, query, corpus_version())}
    finally:
        con.close()


@mcp.tool
def file_finding(title: str, body: str, evidence_ids: list[str], probes: list[dict],
                 approval_id: str, thread_id: str) -> dict:
    """WRITE ACTION: file a finding to the shared issue tracker. Requires an approval_id
    issued by a human for exactly this payload; otherwise the call is refused."""
    payload = {"title": title, "body": body, "evidence_ids": evidence_ids, "probes": probes}
    con = db.connect()
    try:
        reason = db.check_approval(con, approval_id, "file_finding", payload)
        if reason:
            return {"status": "refused", "reason": reason}
        key = db.sha({"thread": thread_id, "payload": payload})
        iid, created = db.file_issue(
            con, idempotency_key=key, thread_id=thread_id, title=title, body=body,
            evidence=evidence_ids, probes=probes, approval_id=approval_id,
            corpus_version=corpus_version(),
        )
        return {"status": "filed" if created else "already_filed", "issue_id": iid}
    finally:
        con.close()


def main() -> None:
    mcp.run(show_banner=False) if "show_banner" in mcp.run.__code__.co_varnames else mcp.run()


if __name__ == "__main__":
    main()
