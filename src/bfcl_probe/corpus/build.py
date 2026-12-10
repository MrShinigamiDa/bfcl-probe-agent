"""Build all corpus indexes plus a manifest with a content hash ("corpus version").

The corpus version keys the probe cache and memory: if the vendored BFCL code,
data, or raw documents change, cached results and remembered findings become stale.
"""
from __future__ import annotations

import hashlib
import json
import time

from bfcl_probe import config
from bfcl_probe.corpus import build_code_index, build_docs, build_task_index


def compute_corpus_version() -> str:
    h = hashlib.sha256()
    roots = [config.BFCL_PKG, config.CORPUS_RAW]
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.suffix in {".py", ".json", ".md", ".txt", ".pdf"} and "__pycache__" not in p.parts:
                h.update(str(p.relative_to(config.ROOT)).encode())
                h.update(p.read_bytes())
    return h.hexdigest()[:16]


def read_manifest() -> dict:
    if config.MANIFEST.exists():
        return json.loads(config.MANIFEST.read_text())
    return {}


def corpus_version() -> str:
    """Version recorded at build time (cheap); falls back to computing it."""
    return read_manifest().get("corpus_version") or compute_corpus_version()


def main() -> dict:
    n_docs = build_docs.main()
    n_code = build_code_index.main()
    n_tasks = build_task_index.main()
    vendored = (config.VENDOR_BFCL / "VENDORED.md")
    manifest = {
        "corpus_version": compute_corpus_version(),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "counts": {"doc_chunks": n_docs, "code_symbols": n_code, "tasks": n_tasks},
        "categories": config.ALLOWED_CATEGORIES,
        "vendored_note": vendored.read_text()[:500] if vendored.exists() else "",
    }
    config.MANIFEST.write_text(json.dumps(manifest, indent=2))
    print(f"corpus_version: {manifest['corpus_version']}")
    return manifest


if __name__ == "__main__":
    main()
