"""Pinecone Sprites Connector client for storyline memory, dedup, and taste vectors.

NOTE: Verified Sprites Pinecone Connector quirk:
  - Index creation (POST /indexes) returns 403 through the connector.
  - Pre-create `deaddrop-memory` once in the Pinecone console.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

from app.config import get_pinecone_index
from app.connectors.base import ConnectorError, get_connector, http_request

_INDEX_HOST_CACHE: dict[str, str] = {}


def _resolve_index_host(gw: str) -> str | None:
    index_name = get_pinecone_index()
    if index_name in _INDEX_HOST_CACHE:
        return _INDEX_HOST_CACHE[index_name]
    resp = http_request("GET", f"{gw}/indexes", timeout=10).json()
    for idx in resp.get("indexes", []):
        if idx.get("name") == index_name and idx.get("host"):
            _INDEX_HOST_CACHE[index_name] = idx["host"]
            return str(idx["host"])
    return None


def _local_vector(text: str, dims: int = 32) -> list[float]:
    """Deterministic hashed bag-of-tokens embedding for offline mock/ranking."""
    vec = [0.0] * dims
    tokens = [t.strip(".,!?:;()[]{}\"'").lower() for t in text.split()]
    for tok in tokens:
        if len(tok) < 2:
            continue
        h = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=4).hexdigest(), 16)
        idx = h % dims
        sign = 1.0 if ((h >> 8) & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine_sim(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def embed_text(text: str, input_type: str = "passage") -> list[float]:
    info = get_connector("pinecone")
    if info.mode != "gateway" or not info.gateway_base_url:
        return _local_vector(text)
    try:
        resp = http_request(
            "POST",
            f"{info.gateway_base_url}/embed",
            json_body={
                "model": "multilingual-e5-large",
                "parameters": {"input_type": input_type, "truncate": "END"},
                "inputs": [{"text": text[:2000]}],
            },
            timeout=15,
        ).json()
        data = resp.get("data") or []
        if data and data[0].get("values"):
            return list(data[0]["values"])
    except ConnectorError:
        pass
    return _local_vector(text)


def upsert_record(
    namespace: str,
    record_id: str,
    text: str,
    metadata: dict[str, Any],
) -> bool:
    info = get_connector("pinecone")
    if info.mode != "gateway" or not info.gateway_base_url:
        return False
    gw = info.gateway_base_url
    host = _resolve_index_host(gw)
    if not host:
        return False
    values = embed_text(text, input_type="passage")
    # Sprites Pinecone connector proxies index data-plane calls by index name/path.
    target = f"{gw}/indexes/{get_pinecone_index()}/vectors/upsert"
    try:
        http_request(
            "POST",
            target,
            json_body={
                "namespace": namespace,
                "vectors": [
                    {
                        "id": record_id,
                        "values": values,
                        "metadata": {**metadata, "text": text[:500]},
                    }
                ],
            },
            timeout=15,
        )
        return True
    except ConnectorError:
        return False


def query_similar(
    namespace: str,
    text: str,
    top_k: int = 4,
) -> list[dict[str, Any]]:
    info = get_connector("pinecone")
    if info.mode != "gateway" or not info.gateway_base_url:
        return []
    gw = info.gateway_base_url
    vector = embed_text(text, input_type="query")
    target = f"{gw}/indexes/{get_pinecone_index()}/query"
    try:
        resp = http_request(
            "POST",
            target,
            json_body={
                "namespace": namespace,
                "vector": vector,
                "topK": top_k,
                "includeMetadata": True,
            },
            timeout=12,
        ).json()
        return list(resp.get("matches") or [])
    except ConnectorError:
        return []


def ping() -> dict[str, Any]:
    info = get_connector("pinecone")
    if info.mode == "mock":
        return {
            "ok": True,
            "mode": "mock",
            "detail": f"Local cosine memory simulating index '{get_pinecone_index()}'",
        }
    if info.mode != "gateway" or not info.gateway_base_url:
        return {"ok": False, "mode": info.mode, "detail": info.note}
    try:
        resp = http_request("GET", f"{info.gateway_base_url}/indexes", timeout=8).json()
        names = [i.get("name") for i in resp.get("indexes", [])]
        target = get_pinecone_index()
        if target in names:
            return {"ok": True, "mode": "gateway", "detail": f"Index '{target}' ready"}
        return {
            "ok": False,
            "mode": "gateway",
            "detail": f"Pre-create index '{target}' in Pinecone console (found: {names})",
        }
    except ConnectorError as exc:
        return {"ok": False, "mode": "gateway", "detail": str(exc)[:160]}
