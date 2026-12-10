"""run_checker: validate arguments, use the probe cache, grade the rest in the sandbox.

The agent supplies ONLY task_id and output strings. The task, its function
schema, and the official answer key are loaded from the pinned BFCL data inside
the worker; the agent can never supply or modify an answer key.
"""
from __future__ import annotations

import re

from bfcl_probe import config
from bfcl_probe.corpus import search
from bfcl_probe.corpus.build import corpus_version
from bfcl_probe.grader.sandbox import run_worker
from bfcl_probe.store import db

_LABEL = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")


def validate(task_id: str, outputs: list) -> str | None:
    s = config.settings()
    t = search.get_task(task_id)
    if not t:
        return f"unknown task_id '{task_id}' (use find_tasks)"
    if t["category"] not in config.ALLOWED_CATEGORIES:
        return f"category '{t['category']}' not allowed"
    if not isinstance(outputs, list) or not outputs:
        return "outputs must be a non-empty list of {label, text}"
    if len(outputs) > s.max_outputs_per_check:
        return f"at most {s.max_outputs_per_check} outputs per call"
    labels = set()
    for o in outputs:
        if not isinstance(o, dict) or "label" not in o or "text" not in o:
            return "each output needs 'label' and 'text'"
        if not _LABEL.match(str(o["label"])):
            return f"bad label '{o['label']}' (letters, digits, _ or -, max 40)"
        if o["label"] in labels:
            return f"duplicate label '{o['label']}'"
        labels.add(o["label"])
        if not isinstance(o["text"], str) or len(o["text"]) > s.max_output_chars:
            return f"text for '{o['label']}' must be a string of <= {s.max_output_chars} chars"
    return None


def run_checker(task_id: str, outputs: list[dict], use_cache: bool = True) -> dict:
    err = validate(task_id, outputs)
    if err:
        return {"status": "invalid_arguments", "error": err}
    t = search.get_task(task_id)
    cv = corpus_version()
    con = db.connect()
    results: dict[str, dict] = {}
    todo = []
    for o in outputs:
        hit = db.cache_get(con, cv, task_id, o["text"]) if use_cache else None
        if hit:
            results[o["label"]] = {**hit, "label": o["label"], "cached": True}
        else:
            todo.append(o)

    status = "ok"
    error = None
    if todo:
        w = run_worker(task_id, t["category"], [{"label": o["label"], "text": o["text"]} for o in todo])
        if w["status"] != "ok":
            status, error = w["status"], w.get("error")
            for o in todo:
                results[o["label"]] = {"label": o["label"], "status": w["status"], "valid": None,
                                       "error_type": None, "error": w.get("error"), "cached": False}
        else:
            for r in w["results"]:
                text = next(o["text"] for o in todo if o["label"] == r["label"])
                if r["status"] in ("ok", "parse_error"):
                    db.cache_put(con, cv, task_id, text, {k: v for k, v in r.items() if k != "label"})
                results[r["label"]] = {**r, "cached": False}
    con.close()
    ordered = [{**results[o["label"]], "text": o["text"]} for o in outputs]
    return {
        "status": status, "error": error, "task_id": task_id, "category": t["category"],
        "corpus_version": cv, "grader": "bfcl_eval.eval_checker.eval_runner (unmodified, vendored)",
        "results": ordered,
    }
