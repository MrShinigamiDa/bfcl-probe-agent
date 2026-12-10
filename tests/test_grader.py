"""Offline tests of the grading layer (no model)."""
from bfcl_probe.grader.checker import run_checker
from bfcl_probe.grader.probes import make_probe


def _run(task, pr):
    return {r["label"]: r for r in run_checker(task, [{"label": l, "text": pr[l]} for l in ("control", "probe", "negative")])["results"]}


def test_controls_and_extra_arg():
    pr = make_probe("simple_python_0", "add_arg", {})
    assert pr["single_change"]
    r = _run("simple_python_0", pr)
    assert r["control"]["valid"] is True
    assert r["negative"]["valid"] is False
    assert r["probe"]["valid"] is False
    assert r["probe"]["error_type"] == "simple_function_checker:unexpected_param"


def test_parallel_order_and_parse_error():
    r = _run("parallel_0", make_probe("parallel_0", "reorder_calls", {}))
    assert r["probe"]["valid"] is True
    res = run_checker("simple_python_0", [{"label": "garbage", "text": "The area is 25"}])
    assert res["results"][0]["status"] == "parse_error"


def test_cache_hit():
    out = [{"label": "c", "text": "[calculate_triangle_area(base=10, height=5)]"}]
    run_checker("simple_python_0", out)
    assert run_checker("simple_python_0", out)["results"][0]["cached"] is True


def test_invalid_arguments():
    assert run_checker("nope_1", [{"label": "a", "text": "x"}])["status"] == "invalid_arguments"
    assert run_checker("simple_python_0", [])["status"] == "invalid_arguments"
    assert "error" in make_probe("simple_python_0", "reorder_calls", {})  # only 1 call


def test_checker_crash_and_timeout(monkeypatch):
    out = [{"label": "c", "text": "[calculate_triangle_area(base=11, height=5)]"}]
    monkeypatch.setenv("FAULT_CHECKER", "crash")
    assert run_checker("simple_python_0", out, use_cache=False)["status"] == "checker_error"
    monkeypatch.setenv("FAULT_CHECKER", "timeout")
    monkeypatch.setenv("CHECKER_TIMEOUT_S", "2")
    assert run_checker("simple_python_0", out, use_cache=False)["status"] == "timeout"
