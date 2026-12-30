"""Shared HTTP client with strict deadlines and zero credential injection."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any

from app.config import ConnectorInfo, discover_connectors


class ConnectorError(RuntimeError):
    """Raised when a Sprites connector gateway call fails."""


@dataclass
class HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str]

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


def get_connector(provider: str) -> ConnectorInfo:
    return discover_connectors()[provider]


def http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: Any | None = None,
    raw_body: bytes | None = None,
    timeout: float = 18.0,
) -> HttpResponse:
    """Perform a bounded-timeout HTTP request. Never injects Authorization headers."""
    req_headers = {"User-Agent": "DeadDropFM/0.1 (+fly-sprites)"}
    if headers:
        req_headers.update(headers)
    data = raw_body
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return HttpResponse(
                status=resp.status,
                body=resp.read(),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        err_body = exc.read() if exc.fp else b""
        raise ConnectorError(
            f"{method} {url} -> HTTP {exc.code}: {err_body[:300].decode('utf-8', errors='replace')}"
        ) from exc
    except Exception as exc:
        raise ConnectorError(f"{method} {url} failed: {exc}") from exc


def build_multipart_ordered(
    fields: list[tuple[str, str]],
    file_field: tuple[str, str, bytes, str],
) -> tuple[bytes, str]:
    """Encode multipart/form-data keeping text fields strictly BEFORE file field.

    Required by Box's upload/files/content gateway endpoint (attributes before file).
    """
    boundary = f"----DeadDropBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )
    fname, filename, content, content_type = file_field
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{fname}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(content)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"
