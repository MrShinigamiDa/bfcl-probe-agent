"""Split documentation (BFCL markdown + anything in corpus/raw) into citable chunks.

Citation ID format:  doc:<source>#<section-slug>.p<n>
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from bfcl_probe import config

# BFCL's own documentation shipped in the vendored folder.
VENDOR_DOCS = [
    "README.md",
    "TEST_CATEGORIES.md",
    "CHANGELOG.md",
    "LOG_GUIDE.md",
    "bfcl_eval/data/README.md",
]

MAX_CHARS = 1200


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:60] or "top"


def _split_markdown(source: str, text: str) -> list[dict]:
    chunks: list[dict] = []
    heading = "top"
    para_n = 0
    buf: list[str] = []

    def flush():
        nonlocal buf, para_n
        body = "\n".join(buf).strip()
        buf = []
        if not body:
            return
        # Split very long paragraphs so each chunk stays readable.
        while body:
            piece, body = body[:MAX_CHARS], body[MAX_CHARS:]
            para_n += 1
            chunks.append({
                "id": f"doc:{source}#{_slug(heading)}.p{para_n}",
                "source": source,
                "section": heading,
                "text": piece,
            })

    for line in text.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            flush()
            heading = m.group(2).strip()
            para_n = 0
            continue
        if not line.strip():
            flush()
            continue
        buf.append(line)
    flush()
    return chunks


def _pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages = []
    for i, page in enumerate(reader.pages, 1):
        # Mark pages as pseudo-headings so citations carry a page number.
        pages.append(f"# page {i}\n" + (page.extract_text() or ""))
    return "\n\n".join(pages)


def load_doc_sources(extra_dir: str | Path | None = None) -> list[tuple[str, str]]:
    """Return (source_name, text) pairs."""
    out: list[tuple[str, str]] = []
    for rel in VENDOR_DOCS:
        p = config.VENDOR_BFCL / rel
        if p.exists():
            name = "bfcl-" + rel.replace("bfcl_eval/", "").replace("/", "-").removesuffix(".md").lower()
            out.append((name, p.read_text(errors="replace")))
    dirs = [config.CORPUS_RAW] + ([Path(extra_dir)] if extra_dir else [])
    for d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.iterdir()):
            if p.suffix.lower() in {".md", ".txt"}:
                out.append((p.stem.lower(), p.read_text(errors="replace")))
            elif p.suffix.lower() == ".pdf":
                out.append((p.stem.lower(), _pdf_text(p)))
    return out


def build_doc_chunks(extra_dir: str | Path | None = None) -> list[dict]:
    chunks: list[dict] = []
    for source, text in load_doc_sources(extra_dir):
        chunks.extend(_split_markdown(source, text))
    # Guarantee unique IDs.
    seen: dict[str, int] = {}
    for c in chunks:
        if c["id"] in seen:
            seen[c["id"]] += 1
            c["id"] = f"{c['id']}-{seen[c['id']]}"
        else:
            seen[c["id"]] = 0
    return chunks


def main() -> int:
    chunks = build_doc_chunks()
    config.CORPUS_BUILD.mkdir(parents=True, exist_ok=True)
    with open(config.DOC_CHUNKS, "w") as f:
        for c in chunks:
            f.write(json.dumps(c) + "\n")
    print(f"doc chunks: {len(chunks)} -> {config.DOC_CHUNKS}")
    return len(chunks)


if __name__ == "__main__":
    main()
