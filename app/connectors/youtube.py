"""YouTube Data API v3 Custom Sprites Connector client (P1 playlist auto-publishing)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import get_youtube_playlist_id
from app.connectors.base import (
    ConnectorError,
    build_multipart_ordered,
    get_connector,
    http_request,
)


def create_playlist(
    title: str,
    description: str,
    privacy_status: str = "unlisted",
) -> dict[str, Any]:
    """Create a real YouTube playlist through the Custom Sprites Connector."""
    info = get_connector("youtube")
    if info.mode != "gateway" or not info.gateway_base_url:
        return {
            "created": False,
            "playlist_id": None,
            "playlist_url": None,
            "reason": "YouTube custom connector not attached; using local DeadDrop video playlist.",
        }
    resp = http_request(
        "POST",
        f"{info.gateway_base_url}/youtube/v3/playlists?part=snippet,status",
        json_body={
            "snippet": {
                "title": title[:140],
                "description": description[:4800],
            },
            "status": {"privacyStatus": privacy_status},
        },
        timeout=25,
    ).json()
    pid = resp.get("id")
    if pid:
        return {
            "created": True,
            "playlist_id": pid,
            "playlist_url": f"https://www.youtube.com/playlist?list={pid}",
            "reason": "ok",
        }
    return {"created": False, "playlist_id": None, "playlist_url": None, "reason": "No playlist id returned."}


def upload_to_playlist(
    mp4_path: Path,
    title: str,
    description: str,
    playlist_id: str | None = None,
    privacy_status: str = "unlisted",
) -> dict[str, Any]:
    """Upload a rendered waveform MP4 and append it to a YouTube playlist."""
    info = get_connector("youtube")
    if info.mode != "gateway" or not info.gateway_base_url:
        return {
            "uploaded": False,
            "video_id": None,
            "playlist_id": playlist_id,
            "playlist_url": None,
            "reason": "YouTube custom connector not attached; MP4 saved in your local DeadDrop playlist.",
        }

    gw = info.gateway_base_url
    target_playlist = playlist_id or get_youtube_playlist_id()
    if not target_playlist:
        pl = create_playlist(
            title=f"{title.split('·')[0].strip()} — Personal Podcast",
            description="Auto-published episodes from DeadDrop FM on Fly.io Sprites.",
            privacy_status=privacy_status,
        )
        target_playlist = pl.get("playlist_id") or ""

    metadata = {
        "snippet": {
            "title": title[:95],
            "description": description[:4800],
            "categoryId": "28",  # Science & Technology
        },
        "status": {"privacyStatus": privacy_status},
    }
    body, ctype = build_multipart_ordered(
        fields=[("metadata", json.dumps(metadata))],
        file_field=("file", mp4_path.name, mp4_path.read_bytes(), "video/mp4"),
    )
    resp = http_request(
        "POST",
        f"{gw}/upload/youtube/v3/videos?uploadType=multipart&part=snippet,status",
        headers={"Content-Type": ctype},
        raw_body=body,
        timeout=90,
    ).json()
    video_id = resp.get("id")
    if video_id and target_playlist:
        try:
            http_request(
                "POST",
                f"{gw}/youtube/v3/playlistItems?part=snippet",
                json_body={
                    "snippet": {
                        "playlistId": target_playlist,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
                timeout=20,
            )
        except ConnectorError:
            pass
    return {
        "uploaded": bool(video_id),
        "video_id": video_id,
        "video_url": f"https://www.youtube.com/watch?v={video_id}" if video_id else None,
        "playlist_id": target_playlist or None,
        "playlist_url": f"https://www.youtube.com/playlist?list={target_playlist}" if target_playlist else None,
        "reason": "ok",
    }


def ping() -> dict[str, Any]:
    info = get_connector("youtube")
    if info.mode == "mock":
        return {
            "ok": True,
            "mode": "mock",
            "detail": "MP4 renderer ready (attach YouTube custom connector for auto-playlist upload)",
        }
    if info.mode != "gateway" or not info.gateway_base_url:
        return {"ok": False, "mode": info.mode, "detail": info.note}
    return {"ok": True, "mode": "gateway", "detail": "YouTube Data API v3 gateway ready"}
