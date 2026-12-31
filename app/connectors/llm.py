"""LLM Sprites Connector client supporting OpenRouter and Anthropic gateways."""

from __future__ import annotations

import json
import re
from typing import Any

from app.config import get_llm_model, get_llm_provider
from app.connectors.base import ConnectorError, get_connector, http_request


def complete_text(
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 2400,
    temperature: float = 0.65,
) -> tuple[str, str]:
    info = get_connector("llm")
    if info.mode != "gateway" or not info.gateway_base_url:
        raise ConnectorError("LLM connector not configured (caller should use structured fallback).")

    gw = info.gateway_base_url
    provider = (info.upstream_provider or get_llm_provider()).lower()
    is_anthropic = provider in ("anthropic", "claude") or "anthropic" in gw.lower()
    default_model = "claude-sonnet-4-5" if is_anthropic else ("gpt-4o-mini" if provider == "openai" else get_llm_model())
    model = get_llm_model() if not (is_anthropic and "/" in get_llm_model()) else default_model
    if provider == "openai" and "/" in model:
        model = default_model

    if is_anthropic:
        resp = http_request(
            "POST",
            f"{gw}/v1/messages",
            headers={"anthropic-version": "2023-06-01"},
            json_body={
                "model": model.replace("anthropic/", ""),
                "max_tokens": max_tokens,
                "temperature": temperature,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            },
            timeout=50,
        ).json()
        blocks = resp.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        return text, f"{provider}:{model}"

    resp = http_request(
        "POST",
        f"{gw}/v1/chat/completions",
        json_body={
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=50,
    ).json()
    choices = resp.get("choices") or []
    text = (choices[0].get("message", {}).get("content") or "") if choices else ""
    return text, f"{provider}:{model}"


def extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def ping() -> dict[str, Any]:
    info = get_connector("llm")
    if info.mode == "mock":
        return {
            "ok": True,
            "mode": "mock",
            "detail": "Deterministic editorial scriptwriter (attach OpenRouter/Anthropic connector for live LLM)",
        }
    if info.mode != "gateway" or not info.gateway_base_url:
        return {"ok": False, "mode": info.mode, "detail": info.note}
    return {
        "ok": True,
        "mode": "gateway",
        "detail": f"{get_llm_provider()} · {get_llm_model()}",
    }
