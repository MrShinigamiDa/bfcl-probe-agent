"""Index every function/method in the relevant part of the vendored BFCL source.

Citation ID format:  code:<path relative to vendor/bfcl>:<qualname>:L<start>-L<end>
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

from bfcl_probe import config

# Parts of BFCL that matter for single-turn AST grading (provider handlers are skipped).
INCLUDE = [
    "bfcl_eval/eval_checker/ast_eval",
    "bfcl_eval/eval_checker/eval_runner.py",
    "bfcl_eval/eval_checker/eval_runner_helper.py",
    "bfcl_eval/utils.py",
    "bfcl_eval/model_handler/utils.py",
    "bfcl_eval/model_handler/base_handler.py",
    "bfcl_eval/model_handler/api_inference/openai_response.py",
    "bfcl_eval/constants",
]


def _files() -> list[Path]:
    out: list[Path] = []
    for rel in INCLUDE:
        p = config.VENDOR_BFCL / rel
        if p.is_dir():
            out.extend(sorted(p.rglob("*.py")))
        elif p.exists():
            out.append(p)
    return out


def code_id(path: str, qualname: str, start: int, end: int) -> str:
    return f"code:{path}:{qualname}:L{start}-L{end}"


def index_file(path: Path) -> list[dict]:
    rel = str(path.relative_to(config.VENDOR_BFCL))
    src = path.read_text(errors="replace")
    lines = src.splitlines()
    tree = ast.parse(src)
    out: list[dict] = []

    def visit(node, prefix: str = ""):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = f"{prefix}{child.name}"
                start, end = child.lineno, child.end_lineno or child.lineno
                if not isinstance(child, ast.ClassDef):
                    body = "\n".join(lines[start - 1:end])
                    out.append({
                        "id": code_id(rel, qual, start, end),
                        "path": rel,
                        "symbol": qual,
                        "name": child.name,
                        "start": start,
                        "end": end,
                        "doc": ast.get_docstring(child) or "",
                        # A searchable preview; full text is served by read_source.
                        "text": body[:3000],
                    })
                visit(child, prefix=f"{qual}.")

    visit(tree)
    return out


def build_code_symbols() -> list[dict]:
    syms: list[dict] = []
    for f in _files():
        syms.extend(index_file(f))
    return syms


def main() -> int:
    syms = build_code_symbols()
    config.CORPUS_BUILD.mkdir(parents=True, exist_ok=True)
    with open(config.CODE_SYMBOLS, "w") as f:
        for s in syms:
            f.write(json.dumps(s) + "\n")
    print(f"code symbols: {len(syms)} -> {config.CODE_SYMBOLS}")
    return len(syms)


if __name__ == "__main__":
    main()
