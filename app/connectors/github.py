"""GitHub Sprites Connector client (read-only allowlist, zero token on disk)."""

from __future__ import annotations

import urllib.parse
from typing import Any

from app.connectors.base import ConnectorError, get_connector, http_request


def fetch_starred_updates(limit: int = 8) -> list[dict[str, Any]]:
    info = get_connector("github")
    if info.mode == "mock":
        return _mock_starred_items()[:limit]
    if info.mode != "gateway" or not info.gateway_base_url:
        raise ConnectorError("GitHub connector is not configured on this Sprite.")

    gw = info.gateway_base_url
    resp = http_request("GET", f"{gw}/user/starred?per_page={min(limit, 15)}&sort=updated", timeout=15)
    repos = resp.json()
    items: list[dict[str, Any]] = []
    for repo in repos[:limit]:
        full_name = repo.get("full_name", "")
        if not full_name:
            continue
        items.extend(_fetch_repo_snapshot(gw, full_name, repo.get("description") or ""))
    return items


def fetch_repo_updates(repos: list[str]) -> list[dict[str, Any]]:
    info = get_connector("github")
    if info.mode == "mock":
        wanted = {r.lower() for r in repos}
        mock = _mock_repo_items()
        matched = [m for m in mock if m.get("repo", "").lower() in wanted]
        return matched or mock[:2]
    if info.mode != "gateway" or not info.gateway_base_url:
        raise ConnectorError("GitHub connector is not configured on this Sprite.")

    gw = info.gateway_base_url
    items: list[dict[str, Any]] = []
    for full_name in repos[:8]:
        full_name = full_name.strip().strip("/")
        if "/" not in full_name:
            continue
        items.extend(_fetch_repo_snapshot(gw, full_name, ""))
    return items


def _fetch_repo_snapshot(gw: str, full_name: str, fallback_desc: str) -> list[dict[str, Any]]:
    owner, repo = full_name.split("/", 1)
    safe_owner = urllib.parse.quote(owner, safe="")
    safe_repo = urllib.parse.quote(repo, safe="")
    out: list[dict[str, Any]] = []

    try:
        rel_resp = http_request(
            "GET",
            f"{gw}/repos/{safe_owner}/{safe_repo}/releases?per_page=2",
            timeout=12,
        )
        releases = rel_resp.json()
        if isinstance(releases, list):
            for rel in releases[:2]:
                tag = rel.get("tag_name") or rel.get("name") or "release"
                body = (rel.get("body") or fallback_desc or "").strip()[:500]
                out.append(
                    {
                        "source": "github_release",
                        "repo": full_name,
                        "title": f"{full_name} {tag}: {rel.get('name') or 'New release'}",
                        "summary": body or f"Published release {tag} for {full_name}.",
                        "url": rel.get("html_url") or f"https://github.com/{full_name}/releases",
                        "published_at": rel.get("published_at") or "",
                        "tags": [repo.lower(), "github", "release"],
                    }
                )
    except ConnectorError:
        pass

    if not out:
        try:
            iss_resp = http_request(
                "GET",
                f"{gw}/repos/{safe_owner}/{safe_repo}/issues?state=open&sort=updated&per_page=2",
                timeout=12,
            )
            issues = iss_resp.json()
            if isinstance(issues, list):
                for iss in issues[:2]:
                    out.append(
                        {
                            "source": "github_issue",
                            "repo": full_name,
                            "title": f"{full_name} #{iss.get('number')}: {iss.get('title')}",
                            "summary": (iss.get("body") or "").strip()[:450],
                            "url": iss.get("html_url") or f"https://github.com/{full_name}/issues",
                            "published_at": iss.get("updated_at") or "",
                            "tags": [repo.lower(), "github", "issues"],
                        }
                    )
        except ConnectorError:
            pass
    return out


def ping() -> dict[str, Any]:
    info = get_connector("github")
    if info.mode == "mock":
        return {"ok": True, "mode": "mock", "detail": "Simulated @deaddrop-listener"}
    if info.mode != "gateway" or not info.gateway_base_url:
        return {"ok": False, "mode": info.mode, "detail": info.note}
    try:
        user = http_request("GET", f"{info.gateway_base_url}/user", timeout=8).json()
        return {"ok": True, "mode": "gateway", "detail": f"Connected as @{user.get('login', 'ok')}"}
    except ConnectorError as exc:
        return {"ok": False, "mode": "gateway", "detail": str(exc)[:160]}


def _mock_repo_items() -> list[dict[str, Any]]:
    return [
        {
            "source": "github_release",
            "repo": "superfly/sprites-docs",
            "title": "Sprites 2.0 adds native Automations cron wakeups and Checkpoint Forking",
            "summary": (
                "Persistent Firecracker microVMs can now wake on a cron schedule, hold a keep-awake "
                "lease while executing long jobs like ffmpeg renders, and fork clean checkpoints "
                "into isolated sandboxes with zero connectors attached."
            ),
            "url": "https://docs.fly.io/sprites",
            "published_at": "2026-12-29T08:00:00Z",
            "tags": ["fly-sprites", "firecracker", "sandboxes", "github"],
            "storyline_key": "sprites-2-evolution",
        },
        {
            "source": "github_release",
            "repo": "firecracker-microvm/firecracker",
            "title": "Firecracker snapshot restore latency trimmed on large dirty pages",
            "summary": (
                "Updated microVM snapshot loading cuts cold-wake jitter for stateful sandboxes "
                "holding multi-gigabyte ext4 root disks while keeping strict minimal device models."
            ),
            "url": "https://github.com/firecracker-microvm/firecracker/releases",
            "published_at": "2026-12-28T18:30:00Z",
            "tags": ["firecracker", "virtualization", "performance", "github"],
            "storyline_key": "sprites-2-evolution",
        },
    ]


def _mock_starred_items() -> list[dict[str, Any]]:
    return [
        {
            "source": "github_release",
            "repo": "sqlite/sqlite",
            "title": "SQLite WAL tuning benchmarks: single-writer throughput with Litestream replication",
            "summary": (
                "Fresh community benchmarks compare WAL checkpoint intervals and mmap sizes "
                "for persistent SQLite databases living directly on cloud microVM ext4 volumes."
            ),
            "url": "https://sqlite.org/wal.html",
            "published_at": "2026-12-29T06:15:00Z",
            "tags": ["sqlite", "wal", "local-first", "database"],
            "storyline_key": "sqlite-wal-ops",
        },
        {
            "source": "github_issue",
            "repo": "astral-sh/uv",
            "title": "Feature discussion: instant warm cache snapshots inside ephemeral agent sandboxes",
            "summary": (
                "Developers discuss baking uv caches into copy-on-write VM checkpoints so "
                "personal agents start Python audio pipelines in under two seconds."
            ),
            "url": "https://github.com/astral-sh/uv",
            "published_at": "2026-12-29T04:00:00Z",
            "tags": ["python", "tooling", "sandboxes", "github"],
        },
    ]
