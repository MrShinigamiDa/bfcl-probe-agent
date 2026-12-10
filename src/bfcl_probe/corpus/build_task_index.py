"""Build a task index (question, functions, answer key, derived fields) for the
allowed BFCL categories, loaded through BFCL's own data loaders.
"""
from __future__ import annotations

import json
import warnings

from bfcl_probe import config


def _derive(entry: dict, gt: list | None, category: str) -> dict:
    funcs = entry.get("function", [])
    question = entry["question"][0][-1]["content"] if entry.get("question") else ""
    param_types: set[str] = set()
    has_optional_schema = False
    for fn in funcs:
        props = fn.get("parameters", {}).get("properties", {})
        req = set(fn.get("parameters", {}).get("required", []))
        for pname, pd in props.items():
            param_types.add(pd.get("type", "?"))
            if pname not in req:
                has_optional_schema = True

    n_calls = len(gt) if gt else 0
    expected_funcs = [list(c.keys())[0] for c in gt] if gt else []
    optional_in_key = False  # some param accepts "" (may be omitted)
    multi_value = False  # some param has >1 accepted value
    string_params: list[str] = []
    if gt:
        for call in gt:
            fname, params = next(iter(call.items()))
            fdesc = next((f for f in funcs if f["name"] == fname), None)
            props = fdesc["parameters"]["properties"] if fdesc else {}
            for pname, vals in params.items():
                if "" in vals:
                    optional_in_key = True
                if len([v for v in vals if v != ""]) > 1:
                    multi_value = True
                if props.get(pname, {}).get("type") == "string":
                    string_params.append(f"{fname}.{pname}")

    return {
        "id": entry["id"],
        "category": category,
        "question": question,
        "functions": funcs,
        "ground_truth": gt,
        "n_functions_available": len(funcs),
        "n_expected_calls": n_calls,
        "expected_functions": expected_funcs,
        "distinct_expected_functions": len(set(expected_funcs)),
        "param_types": sorted(param_types),
        "has_optional_param_schema": has_optional_schema,
        "has_optional_in_answer_key": optional_in_key,
        "has_multiple_accepted_values": multi_value,
        "string_params": string_params,
        "dotted_function_name": any("." in f["name"] for f in funcs),
    }


def build_tasks() -> list[dict]:
    warnings.filterwarnings("ignore")
    from bfcl_eval.utils import load_dataset_entry, load_ground_truth_entry

    out: list[dict] = []
    for cat in config.ALLOWED_CATEGORIES:
        # Same loader flags as BFCL's evaluate_task().
        prompts = load_dataset_entry(cat, include_prereq=False, include_language_specific_hint=False)
        if cat in config.RELEVANCE_CATEGORIES:
            answers = {}
        else:
            answers = {a["id"]: a["ground_truth"] for a in load_ground_truth_entry(cat)}
        for e in prompts:
            out.append(_derive(e, answers.get(e["id"]), cat))
    return out


def main() -> int:
    tasks = build_tasks()
    config.CORPUS_BUILD.mkdir(parents=True, exist_ok=True)
    with open(config.TASKS, "w") as f:
        for t in tasks:
            f.write(json.dumps(t) + "\n")
    print(f"tasks: {len(tasks)} -> {config.TASKS}")
    return len(tasks)


if __name__ == "__main__":
    main()
