"""Run the grading worker in an isolated subprocess with a timeout.

Isolation here is process-level: separate interpreter (-I is not used because the
package must be importable, but cwd is a scratch dir), a placeholder OpenAI key
(BFCL's handler constructor requires one; decode/check never call the network),
proxies pointed at a dead port to block accidental HTTP, and a hard timeout.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

from bfcl_probe import config


def run_worker(task_id: str, category: str, outputs: list[dict], timeout_s: float | None = None) -> dict:
    s = config.settings()
    timeout_s = timeout_s or s.checker_timeout_s
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": str(config.ROOT / "src") + os.pathsep + str(config.VENDOR_BFCL),
        "OPENAI_API_KEY": "offline-placeholder-not-used",
        "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
        "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9",
        "NO_PROXY": "", "TOKENIZERS_PARALLELISM": "false",
        "FAULT_CHECKER": s.fault_checker,
        "BFCL_PROJECT_ROOT": os.environ.get("BFCL_PROJECT_ROOT", str(config.BFCL_RUNTIME)),
    }
    req = {"task_id": task_id, "category": category, "outputs": outputs,
           "grading_model": config.BFCL_GRADING_MODEL}
    with tempfile.TemporaryDirectory(prefix="bfclp-") as cwd:
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "bfcl_probe.grader.worker"],
                input=json.dumps(req), capture_output=True, text=True,
                timeout=timeout_s, env=env, cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            return {"status": "timeout", "error": f"checker exceeded {timeout_s}s"}
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-3:]
        return {"status": "checker_error", "error": " | ".join(tail)[:800]}
    try:
        return {"status": "ok", **json.loads(proc.stdout)}
    except json.JSONDecodeError:
        return {"status": "checker_error", "error": "worker produced non-JSON output: " + proc.stdout[-300:]}
