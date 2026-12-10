"""OpenRouter chat model (OpenAI-compatible) plus usage/cost extraction."""
from __future__ import annotations

from langchain_openai import ChatOpenAI

from bfcl_probe.config import Settings


def make_llm(s: Settings, model: str | None = None) -> ChatOpenAI:
    if not s.openrouter_api_key:
        raise RuntimeError("OPENROUTER_API_KEY is not set (put it in .env)")
    m = model or s.model
    # The model may only use the tools we bind. Server-side extras (OpenRouter web
    # plugin / ":online" variants) would let it fetch outside content we cannot
    # trace or cite, so they are refused here and never requested.
    if m.endswith(":online"):
        raise RuntimeError(f"model '{m}' uses OpenRouter's web plugin; use the base model id")
    extra_body: dict = {"usage": {"include": True}}
    if s.provider_order:
        extra_body["provider"] = {"order": s.provider_order, "allow_fallbacks": False}
    return ChatOpenAI(
        model=m,
        api_key=s.openrouter_api_key,
        base_url=s.base_url,
        temperature=s.temperature,
        max_tokens=s.max_tokens,
        timeout=120,
        max_retries=2,
        extra_body=extra_body,
        default_headers={"X-Title": "bfcl-probe (course project)"},
    )


def usage_of(msg, s: Settings) -> dict:
    """Tokens and USD cost for one AIMessage. Prefers OpenRouter's reported cost."""
    md = getattr(msg, "response_metadata", {}) or {}
    tu = md.get("token_usage") or {}
    um = getattr(msg, "usage_metadata", None) or {}
    tin = um.get("input_tokens") or tu.get("prompt_tokens") or 0
    tout = um.get("output_tokens") or tu.get("completion_tokens") or 0
    cost = tu.get("cost")
    source = "openrouter"
    if cost is None:
        cost = tin / 1e6 * s.price_in + tout / 1e6 * s.price_out
        source = "estimated"
    return {"tokens_in": int(tin), "tokens_out": int(tout), "cost_usd": float(cost),
            "cost_source": source, "model": md.get("model_name") or md.get("model"),
            "provider": md.get("provider") or md.get("model_provider")}


def server_side_tool_use(msg) -> list[str]:
    """Detect signs that the provider ran its own tools (e.g. web search annotations)."""
    md = getattr(msg, "response_metadata", {}) or {}
    ak = getattr(msg, "additional_kwargs", {}) or {}
    flags = []
    for src in (md, ak):
        for key in ("annotations", "citations", "server_tool_use", "web_search"):
            if src.get(key):
                flags.append(key)
    return flags
