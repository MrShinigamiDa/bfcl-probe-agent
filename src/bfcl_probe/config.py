"""Central configuration: paths, model settings, limits, fault switches.

Everything is read from environment variables (optionally via a .env file at the
project root) so evaluation runs can override settings without code changes.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

VENDOR_BFCL = ROOT / "vendor" / "bfcl"
BFCL_PKG = VENDOR_BFCL / "bfcl_eval"
CORPUS_RAW = ROOT / "corpus" / "raw"
CORPUS_BUILD = ROOT / "corpus" / "build"
DATA_DIR = ROOT / "data"
RUNS_DIR = ROOT / "runs"

# BFCL creates result/, score/ and .file_locks/ under its PROJECT_ROOT at import
# time. Redirect that to data/ so the vendored copy is never modified.
BFCL_RUNTIME = DATA_DIR / "bfcl_runtime"
os.environ.setdefault("BFCL_PROJECT_ROOT", str(BFCL_RUNTIME))
BFCL_RUNTIME.mkdir(parents=True, exist_ok=True)

DOC_CHUNKS = CORPUS_BUILD / "doc_chunks.jsonl"
CODE_SYMBOLS = CORPUS_BUILD / "code_symbols.jsonl"
TASKS = CORPUS_BUILD / "tasks.jsonl"
MANIFEST = CORPUS_BUILD / "manifest.json"

# Python, single-turn, AST-graded categories only (project scope).
ALLOWED_CATEGORIES = [
    "simple_python",
    "multiple",
    "parallel",
    "parallel_multiple",
    "irrelevance",
    "live_simple",
    "live_multiple",
    "live_parallel",
    "live_parallel_multiple",
    "live_irrelevance",
    "live_relevance",
]
RELEVANCE_CATEGORIES = {"irrelevance", "live_irrelevance", "live_relevance"}

# BFCL's checker needs a registry model name (used for function-name conversion).
# We use a prompt-mode (non-FC) model with underscore_to_dot=False so the raw
# Python-call text the agent writes is graded exactly as written.
BFCL_GRADING_MODEL = os.getenv("BFCL_GRADING_MODEL", "gpt-4o-mini-2024-07-18")


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass
class Settings:
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", ""))
    base_url: str = field(default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"))
    model: str = field(default_factory=lambda: os.getenv("MODEL", "anthropic/claude-haiku-5.5"))
    judge_model: str = field(default_factory=lambda: os.getenv("JUDGE_MODEL", os.getenv("MODEL", "anthropic/claude-haiku-5.5")))
    temperature: float = field(default_factory=lambda: _f("TEMPERATURE", 0.0))
    max_tokens: int = field(default_factory=lambda: _i("MAX_TOKENS", 2000))
    # Comma-separated provider order; empty = let OpenRouter route.
    provider_order: list[str] = field(default_factory=lambda: [p for p in os.getenv("PROVIDER_ORDER", "").split(",") if p])
    # Fallback prices (USD per 1M tokens) used only if OpenRouter does not return cost.
    price_in: float = field(default_factory=lambda: _f("PRICE_IN_PER_M", 0.10))
    price_out: float = field(default_factory=lambda: _f("PRICE_OUT_PER_M", 0.50))
    # Limits
    max_steps: int = field(default_factory=lambda: _i("MAX_STEPS", 30))
    max_cost_usd: float = field(default_factory=lambda: _f("MAX_COST_USD", 0.50))
    max_seconds: float = field(default_factory=lambda: _f("MAX_SECONDS", 600))
    checker_timeout_s: float = field(default_factory=lambda: _f("CHECKER_TIMEOUT_S", 20))
    max_outputs_per_check: int = field(default_factory=lambda: _i("MAX_OUTPUTS_PER_CHECK", 6))
    max_output_chars: int = field(default_factory=lambda: _i("MAX_OUTPUT_CHARS", 4000))
    max_report_retries: int = field(default_factory=lambda: _i("MAX_REPORT_RETRIES", 2))
    # Databases
    app_db: Path = field(default_factory=lambda: Path(os.getenv("APP_DB", DATA_DIR / "app.db")))
    checkpoint_db: Path = field(default_factory=lambda: Path(os.getenv("CHECKPOINT_DB", DATA_DIR / "checkpoints.db")))
    # Fault switches (for evaluation of failure handling)
    fault_after_step: int = field(default_factory=lambda: _i("FAULT_AFTER_STEP", 0))  # 0 = off
    fault_checker: str = field(default_factory=lambda: os.getenv("FAULT_CHECKER", ""))  # timeout|crash
    # Ablation switch: 0 = final version (repair leaked tool markup in reports), 1 = first version
    disable_repair: bool = field(default_factory=lambda: os.getenv("DISABLE_REPAIR", "0") == "1")
    # Eval-only overlay of extra (e.g. prompt-injection) documents for search_docs
    extra_docs_dir: str = field(default_factory=lambda: os.getenv("BFCLP_EXTRA_DOCS", ""))


def settings() -> Settings:
    return Settings()
