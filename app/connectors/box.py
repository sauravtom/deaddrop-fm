"""Box Sprites Connector client for /DeadDrop/Inbox reads and /DeadDrop/Archive uploads.

NOTE: Verified Sprites Box Connector quirk:
  - Uploads must hit POST {gw}/upload/files/content (NOT /2.0/files/content).
  - Multipart field `attributes` MUST be placed strictly BEFORE `file`.
  - Avoid relying on GET /2.0/files/{id}/versions; track versions in local SQLite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import get_box_archive_folder, get_box_inbox_folder
from app.connectors.base import (
    ConnectorError,
    build_multipart_ordered,
    get_connector,
    http_request,
)


def fetch_inbox_documents(limit: int = 4) -> list[dict[str, Any]]:
    info = get_connector("box")
    if info.mode == "mock":
        return _mock_inbox_docs()[:limit]
    if info.mode != "gateway" or not info.gateway_base_url:
        raise ConnectorError("Box connector is not configured on this Sprite.")

    gw = info.gateway_base_url
    folder_id = get_box_inbox_folder() or "0"
    resp = http_request(
        "GET",
        f"{gw}/2.0/folders/{folder_id}/items?fields=id,name,type,size,modified_at&limit={limit * 3}",
        timeout=15,
    )
    entries = (resp.json() or {}).get("entries", [])
    docs: list[dict[str, Any]] = []
    for entry in entries:
        if entry.get("type") != "file":
            continue
        name = entry.get("name", "")
        if not name.lower().endswith((".md", ".txt", ".pdf")):
            continue
        fid = entry["id"]
        try:
            content_resp = http_request("GET", f"{gw}/2.0/files/{fid}/content", timeout=20)
            extracted = _extract_text(name, content_resp.body)
            if not extracted.strip():
                continue
            docs.append(
                {
                    "source": "box_inbox",
                    "box_file_id": fid,
                    "title": f"Reading list note: {Path(name).stem.replace('-', ' ').replace('_', ' ')}",
                    "summary": extracted[:800],
                    "url": f"https://app.box.com/file/{fid}",
                    "published_at": entry.get("modified_at") or "",
                    "tags": ["box-inbox", "reading-list", "notes"],
                }
            )
            if len(docs) >= limit:
                break
        except ConnectorError:
            continue
    return docs


def _extract_text(filename: str, data: bytes) -> str:
    if filename.lower().endswith(".pdf"):
        try:
            import io
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(io.BytesIO(data))
            return "\n".join((page.extract_text() or "") for page in reader.pages[:4])
        except Exception:
            return "[PDF attached in Box Inbox; install pypdf for full text extraction.]"
    return data.decode("utf-8", errors="replace")


def upload_archive_file(local_path: Path, remote_name: str, content_type: str) -> str:
    """Upload an MP3, MP4, or markdown show-notes file to Box /DeadDrop/Archive."""
    info = get_connector("box")
    if info.mode == "mock":
        return f"mock-box-{remote_name.replace('/', '_')}"
    if info.mode != "gateway" or not info.gateway_base_url:
        raise ConnectorError("Box connector is not configured on this Sprite.")

    folder_id = get_box_archive_folder() or "0"
    gw = info.gateway_base_url
    raw = local_path.read_bytes()
    attributes = json.dumps({"name": remote_name, "parent": {"id": folder_id}})
    # CRITICAL: attributes field MUST precede file field for Box connector gateway.
    body, ctype = build_multipart_ordered(
        fields=[("attributes", attributes)],
        file_field=("file", remote_name, raw, content_type),
    )
    resp = http_request(
        "POST",
        f"{gw}/upload/files/content",
        headers={"Content-Type": ctype},
        raw_body=body,
        timeout=45,
    )
    payload = resp.json() or {}
    entries = payload.get("entries") or []
    if entries and entries[0].get("id"):
        return str(entries[0]["id"])
    return "uploaded"


def ping() -> dict[str, Any]:
    info = get_connector("box")
    if info.mode == "mock":
        return {"ok": True, "mode": "mock", "detail": "Simulated /DeadDrop/Inbox & /Archive"}
    if info.mode != "gateway" or not info.gateway_base_url:
        return {"ok": False, "mode": info.mode, "detail": info.note}
    try:
        folder_id = get_box_archive_folder() or "0"
        http_request("GET", f"{info.gateway_base_url}/2.0/folders/{folder_id}/items?limit=1", timeout=8)
        return {"ok": True, "mode": "gateway", "detail": f"Folder {folder_id} reachable"}
    except ConnectorError as exc:
        return {"ok": False, "mode": "gateway", "detail": str(exc)[:160]}


def _mock_inbox_docs() -> list[dict[str, Any]]:
    return [
        {
            "source": "box_inbox",
            "box_file_id": "box-note-001",
            "title": "From your Box Inbox: Zero-secret agent gateways in practice",
            "summary": (
                "Field notes saved to /DeadDrop/Inbox explaining why keeping OAuth tokens "
                "outside agent sandboxes beats .env rotation scripts: even if an RSS article "
                "attempts prompt injection, the process literally has no key to exfiltrate."
            ),
            "url": "https://fly.io/connectors/",
            "published_at": "2026-12-29T07:00:00Z",
            "tags": ["box-inbox", "security", "connectors", "sprites"],
            "storyline_key": "zero-secret-agents",
        }
    ]
