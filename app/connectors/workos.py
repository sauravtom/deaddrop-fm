"""WorkOS AuthKit / User Management Sprites Connector client (zero raw API key on disk)."""

from __future__ import annotations

import secrets
import urllib.parse
from typing import Any

from app.config import get_workos_client_id
from app.connectors.base import ConnectorError, get_connector, http_request


def build_auth_redirect(redirect_uri: str, email_hint: str = "") -> tuple[str | None, str]:
    """Return (authorize_url, state). Returns (None, state) when running in demo/offline mode."""
    state = secrets.token_urlsafe(16)
    info = get_connector("workos")
    client_id = get_workos_client_id()
    if info.mode != "gateway" or not client_id:
        return None, state

    params = {
        "client_id": client_id,
        "provider": "authkit",
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "state": state,
    }
    if email_hint:
        params["login_hint"] = email_hint
    return f"https://api.workos.com/user_management/authorize?{urllib.parse.urlencode(params)}", state


def exchange_code(code: str) -> dict[str, Any]:
    """Exchange a WorkOS AuthKit authorization code through the Sprites connector gateway."""
    info = get_connector("workos")
    if info.mode != "gateway" or not info.gateway_base_url:
        raise ConnectorError("WorkOS connector is not configured on this Sprite.")

    resp = http_request(
        "POST",
        f"{info.gateway_base_url}/user_management/authenticate",
        json_body={
            "client_id": get_workos_client_id(),
            "grant_type": "authorization_code",
            "code": code,
        },
        timeout=15,
    ).json()
    user = resp.get("user") or {}
    if not user.get("id"):
        raise ConnectorError("WorkOS did not return a valid user object.")
    return {
        "workos_user_id": user["id"],
        "email": user.get("email") or "",
        "name": f"{user.get('first_name') or ''} {user.get('last_name') or ''}".strip()
        or user.get("email", "Listener").split("@")[0],
        "auth_mode": "workos_authkit",
    }


def ping() -> dict[str, Any]:
    info = get_connector("workos")
    if info.mode == "mock":
        return {
            "ok": True,
            "mode": "mock",
            "detail": "Demo AuthKit sign-in ready (attach WorkOS connector for live SSO/Passkeys)",
        }
    if info.mode != "gateway" or not info.gateway_base_url:
        return {"ok": False, "mode": info.mode, "detail": info.note}
    return {
        "ok": True,
        "mode": "gateway",
        "detail": "WorkOS AuthKit gateway ready (no API key on Sprite)",
    }
