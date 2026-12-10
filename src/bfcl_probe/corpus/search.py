"""BM25 keyword search over docs, code symbols, and tasks; exact lookups by ID.

All functions return plain dicts so they can be served as MCP tool results.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from rank_bm25 import BM25Okapi

from bfcl_probe import config


def tokenize(text: str) -> list[str]:
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    toks = re.findall(r"[a-zA-Z0-9]+", text.lower())
    return toks


def _load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        raise FileNotFoundError(f"{path} missing - run `python -m bfcl_probe.cli build-corpus` first")
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


class _Index:
    def __init__(self, rows: list[dict], fields: list[str]):
        self.rows = rows
        self.by_id = {r["id"]: r for r in rows}
        corpus = [tokenize(" ".join(str(r.get(f, "")) for f in fields)) for r in rows]
        self.bm25 = BM25Okapi(corpus) if rows else None

    def search(self, query: str, k: int, pred=None) -> list[dict]:
        if not self.bm25:
            return []
        scores = self.bm25.get_scores(tokenize(query))
        order = sorted(range(len(self.rows)), key=lambda i: -scores[i])
        out = []
        for i in order:
            r = self.rows[i]
            if pred and not pred(r):
                continue
            if scores[i] <= 0 and query.strip():
                break
            out.append((scores[i], r))
            if len(out) >= k:
                break
        return out


@lru_cache(maxsize=1)
def _docs() -> _Index:
    rows = _load_jsonl(config.DOC_CHUNKS)
    extra = config.settings().extra_docs_dir
    if extra:  # eval-only overlay (e.g., prompt-injection documents)
        from bfcl_probe.corpus.build_docs import _split_markdown

        for p in sorted(Path(extra).glob("*.md")):
            rows.extend(_split_markdown(p.stem.lower(), p.read_text()))
    return _Index(rows, ["section", "text", "source"])


@lru_cache(maxsize=1)
def _code() -> _Index:
    return _Index(_load_jsonl(config.CODE_SYMBOLS), ["symbol", "symbol", "doc", "text", "path"])


@lru_cache(maxsize=1)
def _tasks() -> _Index:
    return _Index(_load_jsonl(config.TASKS), ["id", "category", "question", "expected_functions"])


# ---------------------------------------------------------------- public API

def search_docs(query: str, k: int = 5) -> list[dict]:
    return [
        {"citation_id": r["id"], "source": r["source"], "section": r["section"],
         "score": round(float(s), 2), "text": r["text"]}
        for s, r in _docs().search(query, k)
    ]


def search_code(query: str, k: int = 8) -> list[dict]:
    out = []
    for s, r in _code().search(query, k):
        lines = r["text"].splitlines()
        q = set(tokenize(query))
        # Show the best-matching lines as a snippet, grep-style.
        hits = [f"L{r['start'] + i}: {ln.strip()}" for i, ln in enumerate(lines) if q & set(tokenize(ln))][:4]
        out.append({"citation_id": r["id"], "path": r["path"], "symbol": r["symbol"],
                    "lines": f"{r['start']}-{r['end']}", "score": round(float(s), 2),
                    "doc": r["doc"][:200], "snippet": hits or lines[:3]})
    return out


def read_source(symbol: str | None = None, path: str | None = None,
                start: int | None = None, end: int | None = None, max_lines: int = 200) -> dict:
    """Exact source from the vendored copy, by symbol (qualname, e.g.
    'simple_function_checker') or by path + line range."""
    if symbol:
        cands = [r for r in _code().rows if r["symbol"] == symbol or r["name"] == symbol]
        if path:
            cands = [r for r in cands if r["path"] == path]
        if not cands:
            return {"error": f"symbol not found: {symbol}. Use search_code to find symbols."}
        if len(cands) > 1 and not path:
            return {"error": "ambiguous symbol; pass path", "candidates": [c["id"] for c in cands]}
        r = cands[0]
        path, s, e = r["path"], r["start"], r["end"]
    elif path:
        s, e = start or 1, end or ((start or 1) + 80)
    else:
        return {"error": "pass symbol or path"}

    fp = (config.VENDOR_BFCL / path).resolve()
    if config.VENDOR_BFCL.resolve() not in fp.parents or not fp.exists():
        return {"error": f"path not in vendored BFCL: {path}"}
    lines = fp.read_text(errors="replace").splitlines()
    e = min(e, len(lines), s + max_lines - 1)
    numbered = "\n".join(f"{i:4d}  {lines[i - 1]}" for i in range(s, e + 1))
    # Citation for an arbitrary range uses the enclosing symbol if any.
    encl = [r for r in _code().rows if r["path"] == path and r["start"] <= s and r["end"] >= e]
    encl.sort(key=lambda r: r["end"] - r["start"])
    cid = encl[0]["id"] if encl and symbol is None else (r["id"] if symbol else f"code:{path}:L{s}-L{e}")
    return {"citation_id": cid, "path": path, "lines": f"{s}-{e}", "source": numbered}


TASK_FILTERS = {
    "min_calls": lambda t, v: t["n_expected_calls"] >= int(v),
    "max_calls": lambda t, v: t["n_expected_calls"] <= int(v),
    "has_optional": lambda t, v: t["has_optional_in_answer_key"] == bool(v),
    "has_optional_schema": lambda t, v: t["has_optional_param_schema"] == bool(v),
    "has_multiple_accepted_values": lambda t, v: t["has_multiple_accepted_values"] == bool(v),
    "param_type": lambda t, v: v in t["param_types"],
    "has_string_param": lambda t, v: bool(t["string_params"]) == bool(v),
    "min_functions_available": lambda t, v: t["n_functions_available"] >= int(v),
    "dotted_function_name": lambda t, v: t["dotted_function_name"] == bool(v),
    "distinct_functions_min": lambda t, v: t["distinct_expected_functions"] >= int(v),
}


def _task_summary(t: dict) -> dict:
    return {"task_id": t["id"], "category": t["category"], "question": t["question"][:200],
            "expected_functions": t["expected_functions"], "n_expected_calls": t["n_expected_calls"],
            "param_types": t["param_types"], "has_optional": t["has_optional_in_answer_key"],
            "n_functions_available": t["n_functions_available"]}


def find_tasks(category: str | None = None, query: str = "", filters: dict | None = None, k: int = 8) -> dict:
    filters = filters or {}
    bad = [f for f in filters if f not in TASK_FILTERS]
    if bad:
        return {"error": f"unknown filters {bad}", "allowed_filters": list(TASK_FILTERS)}
    if category and category not in config.ALLOWED_CATEGORIES:
        return {"error": f"category not allowed: {category}", "allowed": config.ALLOWED_CATEGORIES}

    def pred(t):
        if category and t["category"] != category:
            return False
        return all(TASK_FILTERS[f](t, v) for f, v in filters.items())

    if query.strip():
        rows = [r for _, r in _tasks().search(query, k, pred)]
    else:
        rows = [t for t in _tasks().rows if pred(t)][:k]
    total = sum(1 for t in _tasks().rows if pred(t))
    return {"total_matching": total, "tasks": [_task_summary(t) for t in rows]}


def get_task(task_id: str) -> dict | None:
    return _tasks().by_id.get(task_id)


def task_view(task_id: str) -> dict:
    t = get_task(task_id)
    if not t:
        return {"error": f"unknown task_id: {task_id}"}
    return {"task_id": t["id"], "category": t["category"], "question": t["question"],
            "functions": t["functions"], "ground_truth": t["ground_truth"],
            "note": ("Answer key semantics: each parameter maps to a list of accepted values; "
                     "\"\" in the list means the parameter may be omitted." if t["ground_truth"] else
                     "Relevance category: no answer key; graded only on whether a function call is decoded.")}


def citation_exists(cid: str) -> bool:
    if cid.startswith("doc:"):
        return cid in _docs().by_id
    if cid.startswith("code:"):
        if cid in _code().by_id:
            return True
        m = re.match(r"code:(.+?):L(\d+)-L(\d+)$", cid)
        return bool(m and (config.VENDOR_BFCL / m.group(1)).exists())
    return get_task(cid.removeprefix("task:")) is not None
