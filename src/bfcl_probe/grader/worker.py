"""Subprocess entry point that grades outputs with BFCL's own evaluation code.

Reads JSON from stdin:  {"task_id": str, "category": str, "outputs": [{"label", "text"}]}
Writes JSON to stdout:  {"results": [{"label", "status", "valid", "error_type", "error", "decoded"}]}

It calls the exact per-entry functions that `bfcl evaluate` uses
(eval_runner._evaluate_single_ast_entry / _evaluate_single_relevance_entry),
with task data loaded through BFCL's own loaders. Nothing in vendor/ is modified.
"""
from __future__ import annotations

import json
import os
import sys
import time
import warnings


def _fault():
    f = os.getenv("FAULT_CHECKER", "")
    if f == "timeout":
        time.sleep(3600)
    elif f == "crash":
        raise RuntimeError("injected checker crash (FAULT_CHECKER=crash)")


def main() -> None:
    warnings.filterwarnings("ignore")
    req = json.loads(sys.stdin.read())
    _fault()

    # Imports are inside main so import cost/failures surface as checker_error.
    from bfcl_eval.constants.enums import Language, ReturnFormat
    from bfcl_eval.eval_checker import eval_runner as er
    from bfcl_eval.utils import load_dataset_entry, load_ground_truth_entry

    model = req["grading_model"]
    cat = req["category"]
    tid = req["task_id"]
    handler = er.get_handler(model)

    prompts = load_dataset_entry(cat, include_prereq=False, include_language_specific_hint=False)
    prompt = next(e for e in prompts if e["id"] == tid)
    relevance = "relevance" in cat  # covers irrelevance / live_irrelevance / live_relevance
    gt = None
    if not relevance:
        gt = next(e for e in load_ground_truth_entry(cat) if e["id"] == tid)["ground_truth"]

    results = []
    for o in req["outputs"]:
        text = o["text"]
        try:
            if relevance:
                r = er._evaluate_single_relevance_entry(handler, tid, text, prompt, model, cat)
            else:
                r = er._evaluate_single_ast_entry(
                    handler, tid, text, gt, prompt, model, cat,
                    language=Language.PYTHON, return_format=ReturnFormat.PYTHON,
                    has_tool_call_tag=False,
                )
            status = "ok"
            et = r.get("error_type")
            if et and et.startswith("ast_decoder:"):
                status = "parse_error"
            decoded = r.get("model_result_decoded", r.get("decoded_result"))
            results.append({
                "label": o["label"], "status": status, "valid": bool(r["valid"]),
                "error_type": et, "error": r.get("error"),
                "decoded": repr(decoded) if decoded is not None else None,
            })
        except Exception as e:  # the checker itself blew up on this input
            results.append({"label": o["label"], "status": "checker_error", "valid": False,
                            "error_type": type(e).__name__, "error": str(e)[:500], "decoded": None})
    sys.stdout.write(json.dumps({"results": results}, default=str))


if __name__ == "__main__":
    main()
