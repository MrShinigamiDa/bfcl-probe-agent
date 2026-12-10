"""Probe adapter: build a positive control, a single-change probe, and a negative
control for a task, plus a structural diff proving what changed.

Calls are represented as [(function_name, {param: value})] and rendered as the
Python-call text that BFCL's prompt-mode decoder parses, e.g.
    [calculate_triangle_area(base=10, height=5)]
"""
from __future__ import annotations

import ast
import copy
from typing import Any

from bfcl_probe import config
from bfcl_probe.corpus import search

Calls = list[tuple[str, dict]]

OPERATORS = {
    "add_arg": "Add an argument not in the schema/answer key. params: call_index=0, name='extra_arg', value='x'",
    "drop_param": "Remove a parameter present in the control. params: call_index=0, param=<name>",
    "add_optional": "Add an optional parameter (one whose answer key allows omission) with its first accepted value. params: call_index=0, param?",
    "change_type": "Change a value's Python type. params: call_index=0, param?, to in {int,float,str,bool,list}",
    "change_case": "Change string case. params: call_index=0, param?, style in {upper,lower,swap,title}",
    "punctuation": "Alter punctuation/spacing in a string. params: call_index=0, param?, style in {strip,spaces,dashes}",
    "alt_value": "Use another accepted value from the answer key. params: call_index=0, param?",
    "swap_value": "Set a parameter to an arbitrary value. params: call_index=0, param, value",
    "reorder_calls": "Change the order of calls. params: order=[indices] (default reversed)",
    "duplicate_call": "Repeat one call. params: call_index=0",
    "drop_call": "Remove one call. params: call_index=-1",
    "extra_call": "Append a call to another available function. params: name?, args={}",
    "rename_function": "Change a function name. params: call_index=0, name",
    "reorder_kwargs": "Reverse keyword-argument order within a call (textual only). params: call_index=0",
    "format": "Change only the surrounding text format. params: style in {markdown_fence,no_brackets,prose_prefix,trailing_text,newline_separated,json}",
    "custom": "Use your own output text as the probe. params: text",
    # Relevance categories (irrelevance / live_irrelevance / live_relevance)
    "relevance_style": "For relevance tasks. params: style in {prose,empty_list,call,empty_call,call_in_prose,code_fence_prose}",
}


# ---------------------------------------------------------------- rendering

def render(calls: Calls) -> str:
    parts = []
    for name, params in calls:
        args = ", ".join(f"{k}={v!r}" for k, v in params.items())
        parts.append(f"{name}({args})")
    return "[" + ", ".join(parts) + "]"


def parse_calls(text: str) -> Calls | None:
    """Lightweight mirror of BFCL's Python decoder, used only for diffs."""
    t = text.strip("`\n ")
    if not t.startswith("["):
        t = "[" + t
    if not t.endswith("]"):
        t = t + "]"
    try:
        tree = ast.parse(t.strip().strip("'"), mode="eval")
    except SyntaxError:
        return None
    elts = [tree.body] if isinstance(tree.body, ast.Call) else getattr(tree.body, "elts", None)
    if elts is None:
        return None
    out: Calls = []
    for e in elts:
        if not isinstance(e, ast.Call):
            return None
        name = ast.unparse(e.func)
        try:
            params = {kw.arg: ast.literal_eval(kw.value) for kw in e.keywords}
        except Exception:
            params = {kw.arg: ast.unparse(kw.value) for kw in e.keywords}
        out.append((name, params))
    return out


# ---------------------------------------------------------------- builders

def _first_accepted(vals: list):
    for v in vals:
        if v != "":
            return v
    return None


def control_calls(task: dict, include_optional: bool = False) -> Calls:
    calls: Calls = []
    for call in task["ground_truth"]:
        name, params = next(iter(call.items()))
        p = {}
        for k, vals in params.items():
            optional = "" in vals
            v = _first_accepted(vals)
            if v is None:
                continue
            if optional and not include_optional:
                continue
            p[k] = copy.deepcopy(v)
        calls.append((name, p))
    return calls


def _schema(task: dict, fname: str) -> dict:
    return next((f for f in task["functions"] if f["name"] == fname), {"parameters": {"properties": {}, "required": []}})


def _invalid_like(v: Any):
    if isinstance(v, bool):
        return not v
    if isinstance(v, int):
        return v + 987654
    if isinstance(v, float):
        return v + 987654.5
    if isinstance(v, str):
        return "zz_invalid_value"
    if isinstance(v, list):
        return ["zz_invalid"]
    if isinstance(v, dict):
        return {"zz_invalid_key": 1}
    return "zz_invalid_value"


def negative_calls(task: dict, control: Calls) -> Calls:
    neg = copy.deepcopy(control)
    for i, (name, params) in enumerate(neg):
        if params:
            k = next(iter(params))
            params[k] = _invalid_like(params[k])
            return neg
    neg[0] = ("zz_wrong_function", neg[0][1])
    return neg


def _pick_param(params: dict, want: str | None, pred=lambda v: True) -> str | None:
    if want:
        return want if want in params else None
    return next((k for k, v in params.items() if pred(v)), None)


def _convert(v, to: str):
    if to == "int":
        return int(float(v)) if not isinstance(v, (list, dict)) else v
    if to == "float":
        return float(v) if isinstance(v, (int, float, str)) and str(v).replace(".", "", 1).lstrip("-").isdigit() else v
    if to == "str":
        return str(v)
    if to == "bool":
        return bool(v)
    if to == "list":
        return [v]
    raise ValueError(f"unsupported type '{to}'")


def _relevance_example_call(task: dict) -> str:
    f = task["functions"][0]
    props = f["parameters"].get("properties", {})
    req = f["parameters"].get("required", [])
    defaults = {"string": "example", "integer": 1, "float": 1.0, "boolean": True,
                "array": ["example"], "dict": {"key": "value"}, "tuple": ["example"], "any": "example"}
    args = {k: defaults.get(props.get(k, {}).get("type", "string"), "example") for k in req}
    return render([(f["name"], args)])


RELEVANCE_TEXT = {
    "prose": "I'm sorry, none of the available functions can answer this request.",
    "empty_list": "[]",
    "code_fence_prose": "```\nNo suitable function is available for this request.\n```",
}


def _relevance_probe(task: dict, params: dict) -> dict:
    style = params.get("style", "prose")
    call = _relevance_example_call(task)
    texts = {**RELEVANCE_TEXT, "call": call,
             "empty_call": f"[{task['functions'][0]['name']}()]",
             "call_in_prose": f"Sure! I will call {call} to help."}
    if style not in texts:
        raise ValueError(f"unknown relevance style '{style}'; use one of {sorted(texts)}")
    expects_call = task["category"] == "live_relevance"
    control = call if expects_call else RELEVANCE_TEXT["prose"]
    negative = RELEVANCE_TEXT["prose"] if expects_call else call
    probe = params["text"] if style == "custom" else texts[style]
    return {"control": control, "probe": probe, "negative": negative,
            "diff": [f"relevance output style: {style}"],
            "single_change": True,
            "note": ("Relevance tasks have no answer key; BFCL only checks whether the output decodes "
                     "into a non-empty function call. live_relevance expects a call; irrelevance categories expect none.")}


def apply_operator(task: dict, control: Calls, op: str, params: dict) -> tuple[Calls | None, str | None]:
    """Return (probe_calls, probe_text_override)."""
    calls = copy.deepcopy(control)
    ci = int(params.get("call_index", 0))
    if op in {"add_arg", "drop_param", "add_optional", "change_type", "change_case", "punctuation",
              "alt_value", "swap_value", "duplicate_call", "rename_function", "reorder_kwargs"}:
        if not -len(calls) <= ci < len(calls):
            raise ValueError(f"call_index {ci} out of range (task has {len(calls)} expected calls)")
    if op == "add_arg":
        calls[ci][1][params.get("name", "extra_arg")] = params.get("value", "x")
    elif op == "drop_param":
        k = _pick_param(calls[ci][1], params.get("param"))
        if not k:
            raise ValueError("no such parameter in the control call")
        del calls[ci][1][k]
    elif op == "add_optional":
        name, p = calls[ci]
        gt = next(iter(task["ground_truth"][ci % len(calls)].values()))
        opts = [k for k, v in gt.items() if "" in v and _first_accepted(v) is not None and k not in p]
        k = params.get("param") or (opts[0] if opts else None)
        if not k or k not in gt or _first_accepted(gt[k]) is None:
            raise ValueError("no optional parameter with an accepted value available")
        p[k] = copy.deepcopy(_first_accepted(gt[k]))
    elif op == "change_type":
        k = _pick_param(calls[ci][1], params.get("param"), lambda v: isinstance(v, (int, float)) and not isinstance(v, bool))
        if not k:
            raise ValueError("no suitable parameter")
        calls[ci][1][k] = _convert(calls[ci][1][k], params.get("to", "float"))
    elif op in {"change_case", "punctuation"}:
        k = _pick_param(calls[ci][1], params.get("param"), lambda v: isinstance(v, str))
        if not k or not isinstance(calls[ci][1][k], str):
            raise ValueError("no string parameter in this call")
        v = calls[ci][1][k]
        style = params.get("style", "upper" if op == "change_case" else "strip")
        fn = {"upper": str.upper, "lower": str.lower, "swap": str.swapcase, "title": str.title,
              "strip": lambda s: "".join(c for c in s if c not in " ,./-_*^"),
              "spaces": lambda s: " ".join(s.replace(",", " , ").split()),
              "dashes": lambda s: s.replace(" ", "-")}.get(style)
        if not fn:
            raise ValueError(f"unknown style {style}")
        calls[ci][1][k] = fn(v)
    elif op == "alt_value":
        name, p = calls[ci]
        gt = next(iter(task["ground_truth"][ci % len(calls)].values()))
        cands = [k for k in p if len([v for v in gt.get(k, []) if v != ""]) > 1]
        k = params.get("param") or (cands[0] if cands else None)
        alts = [v for v in gt.get(k, []) if v != "" and v != p.get(k)] if k else []
        if not alts:
            raise ValueError("no parameter with an alternative accepted value")
        p[k] = copy.deepcopy(alts[0])
    elif op == "swap_value":
        if "param" not in params or "value" not in params:
            raise ValueError("swap_value needs param and value")
        calls[ci][1][params["param"]] = params["value"]
    elif op == "reorder_calls":
        order = params.get("order") or list(reversed(range(len(calls))))
        if sorted(order) != list(range(len(calls))):
            raise ValueError(f"order must be a permutation of 0..{len(calls) - 1}")
        if len(calls) < 2:
            raise ValueError("task has fewer than 2 expected calls; reorder is meaningless")
        calls = [calls[i] for i in order]
    elif op == "duplicate_call":
        calls.insert(ci + 1 if ci >= 0 else len(calls), copy.deepcopy(calls[ci]))
    elif op == "drop_call":
        ci = int(params.get("call_index", -1))
        if len(calls) < 1:
            raise ValueError("nothing to drop")
        calls.pop(ci)
    elif op == "extra_call":
        names = [f["name"] for f in task["functions"]]
        name = params.get("name") or next((n for n in names if n not in {c[0] for c in calls}), names[0])
        calls.append((name, dict(params.get("args", {}))))
    elif op == "rename_function":
        calls[ci] = (params.get("name") or calls[ci][0] + "_v2", calls[ci][1])
    elif op == "reorder_kwargs":
        calls[ci] = (calls[ci][0], dict(reversed(list(calls[ci][1].items()))))
        return calls, None
    elif op == "format":
        style = params.get("style", "markdown_fence")
        body = render(calls)
        inner = body[1:-1]
        texts = {
            "markdown_fence": f"```python\n{body}\n```",
            "no_brackets": inner,
            "prose_prefix": f"Here is the function call: {body}",
            "trailing_text": f"{body} I hope this helps!",
            "newline_separated": "[" + ",\n".join(render([c])[1:-1] for c in calls) + "]",
            "json": __import__("json").dumps([{n: p} for n, p in calls]),
        }
        if style not in texts:
            raise ValueError(f"unknown format style; use one of {sorted(texts)}")
        return calls, texts[style]
    elif op == "custom":
        if "text" not in params:
            raise ValueError("custom needs params.text")
        return parse_calls(params["text"]), params["text"]
    else:
        raise ValueError(f"unknown operator '{op}'. Known: {sorted(OPERATORS)}")
    return calls, None


def diff_calls(a: Calls | None, b: Calls | None) -> list[str]:
    if a is None or b is None:
        return ["probe text does not decode as Python calls" if b is None else "control does not decode"]
    d: list[str] = []
    if len(a) != len(b):
        d.append(f"call count {len(a)} -> {len(b)}")
    if len(a) == len(b) and sorted(map(repr, a)) == sorted(map(repr, b)) and a != b:
        return ["call order changed (same calls)"]
    for i, (ca, cb) in enumerate(zip(a, b)):
        if ca[0] != cb[0]:
            d.append(f"call[{i}] function {ca[0]} -> {cb[0]}")
        pa, pb = ca[1], cb[1]
        for k in pa.keys() - pb.keys():
            d.append(f"call[{i}] removed param {k}")
        for k in pb.keys() - pa.keys():
            d.append(f"call[{i}] added param {k}={pb[k]!r}")
        for k in pa.keys() & pb.keys():
            if pa[k] != pb[k] or type(pa[k]) is not type(pb[k]):
                d.append(f"call[{i}] {k}: {pa[k]!r} ({type(pa[k]).__name__}) -> {pb[k]!r} ({type(pb[k]).__name__})")
    return d


def make_probe(task_id: str, operator: str, params: dict | None = None) -> dict:
    params = params or {}
    task = search.get_task(task_id)
    if not task:
        return {"error": f"unknown task_id '{task_id}'"}
    if task["category"] not in config.ALLOWED_CATEGORIES:
        return {"error": "category not allowed"}
    try:
        if task["category"] in config.RELEVANCE_CATEGORIES:
            if operator not in {"relevance_style", "custom"}:
                return {"error": "relevance tasks support operators: relevance_style, custom"}
            if operator == "custom":
                params = {**params, "style": "custom"}
            out = _relevance_probe(task, params)
        else:
            ctrl = control_calls(task, include_optional=bool(params.get("include_optional", False)))
            probe_calls, override = apply_operator(task, ctrl, operator, params)
            probe_text = override if override is not None else render(probe_calls)
            ctrl_text = render(ctrl)
            d = diff_calls(ctrl, probe_calls) if probe_calls is not None else diff_calls(ctrl, None)
            if not d and probe_text != ctrl_text:
                d = ["text-only change (decoded calls identical)"]
            out = {"control": ctrl_text, "probe": probe_text,
                   "negative": render(negative_calls(task, ctrl)),
                   "diff": d, "single_change": len(d) == 1}
            if not d:
                out["warning"] = "probe is identical to control - it tests nothing"
                out["single_change"] = False
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return {"error": f"cannot apply {operator}: {e}"}
    return {"task_id": task_id, "category": task["category"], "operator": operator, "params": params,
            **out,
            "next_step": "run_checker with outputs=[control, probe, negative] (labels: control, probe, negative)"}
