"""Runtime configuration, Sprites 2.0 connector discovery, and zero-secret audit."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("DEADDROP_DATA_DIR", str(ROOT_DIR / "data")))
EPISODES_DIR = DATA_DIR / "episodes"
UPLOADS_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "deaddrop.db"
STATIC_DIR = ROOT_DIR / "app" / "static"
ASSETS_DIR = STATIC_DIR / "assets"
SPRITE_SOCK = Path("/.sprite/api.sock")

CONNECTOR_PROVIDERS = ("workos", "github", "box", "pinecone", "deepgram", "llm", "youtube")

# Env variable name patterns that would indicate a raw credential leaked into the Sprite.
_SECRET_NAME_RE = re.compile(
    r"(API_?KEY|ACCESS_?TOKEN|AUTH_?TOKEN|SECRET|PASSWORD|PRIVATE_?KEY|"
    r"OPENAI_API|ANTHROPIC_API|OPENROUTER_API|DEEPGRAM_API|PINECONE_API|"
    r"BOX_CLIENT|BOX_DEVELOPER|GH_TOKEN|GITHUB_TOKEN|YOUTUBE_API|WORKOS_API)",
    re.IGNORECASE,
)


@dataclass
class ConnectorInfo:
    provider: str
    mode: str  # "gateway" | "mock" | "unconfigured"
    gateway_base_url: str | None = None
    source: str = "none"  # "sprite-env" | "env-gateway" | "mock" | "none"
    note: str = ""
    allowed_paths: list[str] = field(default_factory=list)
    upstream_provider: str = ""


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    EPISODES_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)


def get_mock_mode() -> bool:
    val = os.getenv("DEADDROP_MOCK", "").strip().lower()
    if val in ("1", "true", "yes"):
        return True
    if val in ("0", "false", "no"):
        return False
    # Default to mock mode automatically when not running inside a Sprite with connectors.
    return not bool(shutil.which("sprite-env")) and not any(
        os.getenv(f"DEADDROP_GW_{p.upper()}") for p in CONNECTOR_PROVIDERS
    )


def get_public_base_url(fallback_host: str = "http://localhost:8080") -> str:
    env_url = os.getenv("DEADDROP_PUBLIC_URL", "").strip().rstrip("/")
    if env_url:
        return env_url
    return fallback_host.rstrip("/")


def get_llm_provider() -> str:
    return os.getenv("DEADDROP_LLM_PROVIDER", "openrouter").strip().lower()


def get_llm_model() -> str:
    provider = get_llm_provider()
    default_model = (
        "claude-sonnet-4-5" if provider == "anthropic" else "anthropic/claude-sonnet-4.5"
    )
    return os.getenv("DEADDROP_LLM_MODEL", default_model).strip()


def get_pinecone_index() -> str:
    return os.getenv("DEADDROP_PINECONE_INDEX", "deaddrop-memory").strip()


def get_box_inbox_folder() -> str:
    return os.getenv("DEADDROP_BOX_INBOX_FOLDER_ID", "").strip()


def get_box_archive_folder() -> str:
    return os.getenv("DEADDROP_BOX_ARCHIVE_FOLDER_ID", "").strip()


def get_youtube_playlist_id() -> str:
    return os.getenv("DEADDROP_YOUTUBE_PLAYLIST_ID", "").strip()


def get_workos_client_id() -> str:
    return os.getenv("DEADDROP_WORKOS_CLIENT_ID", "").strip()


_EXPECTED_CONNECTOR_HINTS: dict[str, tuple[str, ...]] = {
    "workos": ("workos",),
    "github": ("github",),
    "box": ("box.com", "box"),
    "pinecone": ("pinecone",),
    "deepgram": ("deepgram",),
    "llm": ("openrouter", "anthropic", "claude", "openai"),
    "youtube": ("googleapis.com", "youtube"),
}


def _connector_matches_provider(provider: str, entry: dict[str, Any]) -> bool:
    hints = _EXPECTED_CONNECTOR_HINTS.get(provider, (provider,))
    haystack = " ".join(
        str(entry.get(k) or "") for k in ("provider", "display_name", "upstream_host")
    ).lower()
    if provider == "youtube" and "dataxapi" in haystack:
        return False
    return any(h in haystack for h in hints)


def _probe_sprite_env(provider: str) -> tuple[str, str] | None:
    """Ask Sprites 2.0 sprite-env for (gateway_base_url, upstream_provider) without holding any key."""
    if not shutil.which("sprite-env"):
        return None
    query_names = [provider]
    if provider == "llm":
        explicit = os.getenv("DEADDROP_LLM_PROVIDER", "").strip().lower()
        query_names = ([explicit] if explicit else []) + ["anthropic", "claude", "openrouter", "openai"]
    for name in dict.fromkeys(query_names):
        try:
            proc = subprocess.run(
                ["sprite-env", "connectors", "find", name],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                continue
            payload = json.loads(proc.stdout)
            match_state = str(payload.get("match") or "").lower()
            match = payload.get("connector") or {}
            if match_state == "connected" and _connector_matches_provider(provider, match):
                gw = match.get("gateway_base_url")
                if gw:
                    up = str(match.get("provider") or name).lower()
                    return str(gw).rstrip("/"), up
            for item in payload.get("connections") or []:
                if _connector_matches_provider(provider, item) and item.get("gateway_base_url"):
                    up = str(item.get("provider") or name).lower()
                    return str(item["gateway_base_url"]).rstrip("/"), up
        except (subprocess.SubprocessError, json.JSONDecodeError, OSError):
            continue
    return None


_ALLOWED_POLICIES: dict[str, list[str]] = {
    "workos": [
        "GET /user_management/authorize",
        "POST /user_management/authenticate",
        "GET /user_management/users*",
    ],
    "github": [
        "GET /user",
        "GET /user/starred",
        "GET /repos/*/releases*",
        "GET /repos/*/issues*",
        "GET /repos/*/commits*",
        "GET /search/repositories*",
    ],
    "box": [
        "GET/POST /2.0/folders*",
        "GET /2.0/files/*/content",
        "POST /upload/files/content",
    ],
    "pinecone": [
        "GET /indexes*",
        "POST /embed",
        "POST /rerank",
        "POST /*/vectors/*",
        "POST /*/query",
    ],
    "deepgram": ["POST /v1/listen*", "POST /v1/speak*"],
    "llm": ["POST /v1/chat/completions", "POST /v1/messages"],
    "youtube": [
        "POST /youtube/v3/playlists*",
        "POST /upload/youtube/v3/videos*",
        "POST /youtube/v3/playlistItems*",
    ],
}


_CONN_CACHE: tuple[float, dict[str, ConnectorInfo]] | None = None
_CONN_CACHE_TTL_SEC = 10.0


def invalidate_connector_cache() -> None:
    global _CONN_CACHE
    _CONN_CACHE = None


def discover_connectors() -> dict[str, ConnectorInfo]:
    """Discover gateway URLs via sprite-env (Sprites 2) or DEADDROP_GW_* (Sprites 1), cached 10s."""
    import time

    global _CONN_CACHE
    now = time.monotonic()
    if _CONN_CACHE is not None and (now - _CONN_CACHE[0]) < _CONN_CACHE_TTL_SEC:
        return _CONN_CACHE[1]

    mock_mode = get_mock_mode()
    result: dict[str, ConnectorInfo] = {}
    for provider in CONNECTOR_PROVIDERS:
        found = _probe_sprite_env(provider)
        if found:
            gw, upstream_provider = found
            result[provider] = ConnectorInfo(
                provider=provider,
                mode="gateway",
                gateway_base_url=gw,
                source="sprite-env",
                note=f"Live Sprites 2.0 gateway ({upstream_provider}; key injected in control plane)",
                allowed_paths=_ALLOWED_POLICIES[provider],
                upstream_provider=upstream_provider,
            )
            continue
        env_gw = os.getenv(f"DEADDROP_GW_{provider.upper()}", "").strip().rstrip("/")
        if env_gw:
            result[provider] = ConnectorInfo(
                provider=provider,
                mode="gateway",
                gateway_base_url=env_gw,
                source="env-gateway",
                note="Configured Sprites gateway URL (zero raw key on disk)",
                allowed_paths=_ALLOWED_POLICIES[provider],
                upstream_provider=get_llm_provider() if provider == "llm" else provider,
            )
            continue
        if mock_mode:
            result[provider] = ConnectorInfo(
                provider=provider,
                mode="mock",
                gateway_base_url=None,
                source="mock",
                note="Offline demo simulation (set Sprites connector for live calls)",
                allowed_paths=_ALLOWED_POLICIES[provider],
            )
        else:
            result[provider] = ConnectorInfo(
                provider=provider,
                mode="unconfigured",
                gateway_base_url=None,
                source="none",
                note="Connector not yet granted to this Sprite",
                allowed_paths=_ALLOWED_POLICIES[provider],
            )
    _CONN_CACHE = (now, result)
    return result


def env_secret_audit() -> dict[str, Any]:
    """Verify no raw third-party API keys or tokens reside in process environment."""
    flagged: list[str] = []
    for key in sorted(os.environ.keys()):
        if key.startswith("DEADDROP_"):
            continue
        if key == "DBUS_SESSION_BUS_ADDRESS":
            continue
        if _SECRET_NAME_RE.search(key):
            # Ignore empty vars and Sprites platform internal markers
            if os.environ.get(key):
                flagged.append(key)
    return {
        "raw_api_keys_in_env": len(flagged),
        "flagged_names": flagged,
        "running_on_sprite": SPRITE_SOCK.exists() or bool(shutil.which("sprite-env")),
        "mock_mode": get_mock_mode(),
    }


def generate_feed_token() -> str:
    return secrets.token_urlsafe(18)
