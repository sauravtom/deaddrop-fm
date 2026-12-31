"""FastAPI server for DeadDrop FM Studio, Podcast 2.0 RSS feed, Range audio, and feedback."""

from __future__ import annotations

import asyncio
import html
import json
import threading
import uuid
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import catalog, db, feedback
from app.config import (
    ASSETS_DIR,
    EPISODES_DIR,
    STATIC_DIR,
    UPLOADS_DIR,
    discover_connectors,
    ensure_dirs,
    env_secret_audit,
    get_public_base_url,
)
from app.connectors import box, deepgram, github, llm, pinecone, workos, youtube
from app.connectors.base import ConnectorError
from app.pipeline import produce, rss
from app.seed_demo import seed_demo_if_empty

SESSION_COOKIE = "deaddrop_session"
_OAUTH_STATES: set[str] = set()

ensure_dirs()
db.init_db()

app = FastAPI(title="DeadDrop FM", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")
app.mount("/uploads", StaticFiles(directory=str(UPLOADS_DIR)), name="uploads")


@app.on_event("startup")
def _startup() -> None:
    ensure_dirs()
    db.init_db()
    if not db.list_episodes():
        seed_demo_if_empty()


def _base_url(request: Request) -> str:
    host = str(request.base_url).rstrip("/")
    return get_public_base_url(host)


def _check_token(token: str | None, allow_empty_in_studio: bool = False) -> None:
    expected = db.get_feed_token()
    if not expected:
        return
    if allow_empty_in_studio and not token:
        return
    if token != expected:
        raise HTTPException(status_code=403, detail="Invalid feed token.")


def _range_file_response(file_path: Path, media_type: str, request: Request) -> Response:
    """Serve audio/video with strict HTTP 206 Range support for Apple Podcasts / Pocket Casts."""
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Media file not found.")
    file_size = file_path.stat().st_size
    range_header = request.headers.get("range")
    if not range_header:
        return FileResponse(
            str(file_path),
            media_type=media_type,
            headers={"Accept-Ranges": "bytes", "Content-Length": str(file_size)},
        )

    try:
        units, rng = range_header.split("=", 1)
        if units.strip().lower() != "bytes":
            raise ValueError("Unsupported range unit")
        start_s, end_s = rng.split("-", 1)
        start = int(start_s) if start_s.strip() else 0
        end = int(end_s) if end_s.strip() else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start < 0:
            raise ValueError("Out of bounds")
    except ValueError:
        return Response(
            status_code=416,
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    length = end - start + 1

    def _stream() -> Iterator[bytes]:
        with file_path.open("rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(65536, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        _stream(),
        status_code=206,
        media_type=media_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(length),
        },
    )


# ---------------------------------------------------------------------------
# Studio SPA & Public Podcast Distribution
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def studio_home() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"), media_type="text/html")


@app.get("/feed.xml")
def podcast_feed(request: Request, token: str = Query(default="")) -> Response:
    _check_token(token, allow_empty_in_studio=False)
    xml = rss.build_rss_xml(
        episodes=db.list_episodes(),
        settings=db.get_settings(),
        base_url=_base_url(request),
        token=db.get_feed_token(),
    )
    return Response(
        content=xml,
        media_type="application/rss+xml; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/episodes/{episode_id}/audio.mp3")
def episode_audio(
    episode_id: str, request: Request, token: str = Query(default="")
) -> Response:
    _check_token(token, allow_empty_in_studio=True)
    return _range_file_response(EPISODES_DIR / episode_id / "episode.mp3", "audio/mpeg", request)


@app.get("/episodes/{episode_id}/video.mp4")
def episode_video(
    episode_id: str, request: Request, token: str = Query(default="")
) -> Response:
    _check_token(token, allow_empty_in_studio=True)
    return _range_file_response(EPISODES_DIR / episode_id / "episode.mp4", "video/mp4", request)


@app.get("/episodes/{episode_id}/cover.png")
def episode_cover(episode_id: str, token: str = Query(default="")) -> FileResponse:
    _check_token(token, allow_empty_in_studio=True)
    p = EPISODES_DIR / episode_id / "cover.png"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Cover not found.")
    return FileResponse(str(p), media_type="image/png")


@app.get("/episodes/{episode_id}/chapters.json")
def episode_chapters(episode_id: str, token: str = Query(default="")) -> FileResponse:
    _check_token(token, allow_empty_in_studio=True)
    p = EPISODES_DIR / episode_id / "chapters.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Chapters not found.")
    return FileResponse(str(p), media_type="application/json+chapters")


@app.get("/episodes/{episode_id}/transcript.json")
def episode_transcript(episode_id: str, token: str = Query(default="")) -> FileResponse:
    _check_token(token, allow_empty_in_studio=True)
    p = EPISODES_DIR / episode_id / "transcript.json"
    if not p.exists():
        raise HTTPException(status_code=404, detail="Transcript not found.")
    return FileResponse(str(p), media_type="application/json")


# ---------------------------------------------------------------------------
# Show-Note Mobile Feedback Landing Pages (Bot-Prefetch Safe!)
# ---------------------------------------------------------------------------

def _mobile_page_shell(title: str, body_html: str) -> HTMLResponse:
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{html.escape(title)} · DeadDrop FM</title>
  <link rel="stylesheet" href="/static/styles.css">
</head>
<body class="mobile-fb-body">
  <main class="mobile-fb-card">
    <div class="brand-mark"><span class="brand-dot"></span>DEADDROP FM · FEEDBACK</div>
    {body_html}
    <p class="fb-back-link"><a href="/">← Back to Broadcast Studio</a></p>
  </main>
</body>
</html>"""
    )


@app.get("/f/{episode_id}/{seq}", response_class=HTMLResponse)
def show_note_vote_page(
    episode_id: str,
    seq: int,
    v: str = Query(default="up"),
    t: str = Query(default=""),
) -> HTMLResponse:
    _check_token(t, allow_empty_in_studio=False)
    ep = db.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found.")
    seg = next((s for s in ep["segments"] if s["seq"] == seq), None)
    if not seg:
        raise HTTPException(status_code=404, detail="Segment not found.")
    vote_val = 1 if v == "up" else -1
    label = "More like this" if vote_val == 1 else "Less of this"
    tags = ", ".join(seg.get("topic_tags") or [])
    # Bot-prefetch safe: GET displays confirm form, POST commits the feedback!
    return _mobile_page_shell(
        label,
        f"""
        <h1>{html.escape(label)}</h1>
        <p class="muted">Segment: <strong>{html.escape(seg['headline'])}</strong><br>
        Topics affected: <span class="mono">{html.escape(tags)}</span></p>
        <form method="post" action="/f/{html.escape(episode_id)}/{seq}/confirm">
          <input type="hidden" name="token" value="{html.escape(t)}">
          <input type="hidden" name="vote" value="{vote_val}">
          <label for="note">Optional note for tomorrow's hosts</label>
          <textarea id="note" name="note" rows="3" placeholder="e.g., Go deeper on WAL benchmarks, skip minor CSS patches..."></textarea>
          <button type="submit" class="btn btn-primary full-width">Confirm &amp; Train Next Episode</button>
        </form>
        <p class="tiny muted">Confirmation button prevents feed scanners from accidentally altering your taste profile.</p>
        """,
    )


@app.post("/f/{episode_id}/{seq}/confirm", response_class=HTMLResponse)
def show_note_vote_confirm(
    episode_id: str,
    seq: int,
    token: str = Form(...),
    vote: int = Form(...),
    note: str = Form(default=""),
) -> HTMLResponse:
    _check_token(token, allow_empty_in_studio=False)
    ep = db.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found.")
    seg = next((s for s in ep["segments"] if s["seq"] == seq), None)
    fb = feedback.record_feedback(
        episode_id=episode_id,
        segment_id=seg["id"] if seg else None,
        source="rss_link",
        vote=1 if vote > 0 else -1,
        note_text=note,
    )
    rules = fb["derived_rules"]
    summary = []
    if rules.get("boost"):
        summary.append(f"Dialing UP: {', '.join(rules['boost'])}")
    if rules.get("mute"):
        summary.append(f"Dialing DOWN: {', '.join(rules['mute'])}")
    return _mobile_page_shell(
        "Saved",
        f"""
        <h1>Locked in for tomorrow's show.</h1>
        <p class="status-good mono">{html.escape(' · '.join(summary) or 'Preference recorded')}</p>
        <p class="muted">Saved to SQLite &amp; Pinecone memory. Open the Studio and click <strong>Generate Episode</strong> to hear Maya &amp; Devon react immediately.</p>
        """,
    )


@app.get("/feedback/{episode_id}", response_class=HTMLResponse)
def episode_voice_feedback_page(
    episode_id: str, t: str = Query(default="")
) -> HTMLResponse:
    _check_token(t, allow_empty_in_studio=False)
    ep = db.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found.")
    return _mobile_page_shell(
        "Voice Note",
        f"""
        <h1>Talk back to the hosts</h1>
        <p class="muted">Episode: <strong>{html.escape(ep['title'])}</strong></p>
        <form id="text-fb-form" method="post" action="/f/{html.escape(episode_id)}/0/confirm">
          <input type="hidden" name="token" value="{html.escape(t)}">
          <input type="hidden" name="vote" value="0">
          <label for="voice-note-text">Type a note (or record audio below)</label>
          <textarea id="voice-note-text" name="note" rows="3" placeholder="What should Maya & Devon cover more or drop tomorrow?"></textarea>
          <button type="submit" class="btn btn-primary full-width">Send Text Note</button>
        </form>
        <div class="divider">or record voice (Deepgram Nova-3)</div>
        <button id="rec-btn" type="button" class="btn btn-secondary full-width" data-ep="{html.escape(episode_id)}" data-token="{html.escape(t)}">Record Voice Note</button>
        <p id="rec-status" class="mono tiny muted"></p>
        <script src="/static/mobile-fb.js"></script>
        """,
    )


# ---------------------------------------------------------------------------
# JSON REST API
# ---------------------------------------------------------------------------

class BeatPayload(BaseModel):
    id: str | None = None
    kind: str
    name: str
    config: dict[str, Any] = {}
    priority: float = 1.0
    enabled: bool = True


class SettingsPayload(BaseModel):
    show_name: str | None = None
    show_tagline: str | None = None
    target_minutes: str | None = None
    host_tone: str | None = None
    host_a_name: str | None = None
    host_b_name: str | None = None
    cron_schedule: str | None = None
    youtube_playlist_url: str | None = None


class FeedbackPayload(BaseModel):
    episode_id: str
    segment_id: str | None = None
    vote: int | None = None
    note_text: str | None = None
    source: str = "studio_ui"


class WorkOSStartPayload(BaseModel):
    email: str = ""


class DemoAuthPayload(BaseModel):
    name: str
    email: str


class OnboardingPayload(BaseModel):
    selected_topics: list[str] = []
    custom_inputs: list[str] = []
    enabled_connectors: list[str] = []
    show_name: str | None = None
    target_minutes: str | None = None
    host_tone: str | None = None


def _current_user(request: Request) -> dict[str, Any] | None:
    sid = request.cookies.get(SESSION_COOKIE)
    return db.get_user_by_session(sid)


def _playlist_info(base: str, user: dict[str, Any] | None) -> dict[str, Any]:
    if user and user.get("youtube_playlist_url"):
        return {
            "url": user["youtube_playlist_url"],
            "mode": "youtube_live",
            "label": "Live YouTube Playlist",
        }
    settings = db.get_settings()
    if settings.get("youtube_playlist_url"):
        return {
            "url": settings["youtube_playlist_url"],
            "mode": "youtube_live",
            "label": "Live YouTube Playlist",
        }
    slug = (user or {}).get("playlist_slug") or "my-show"
    return {
        "url": f"{base}/playlist/{slug}",
        "mode": "local_preview",
        "label": "Video Playlist (Demo Preview · attach YouTube connector for youtube.com URL)",
    }


def _beats_from_onboarding(selected_topics: list[str], custom_inputs: list[str]) -> list[dict[str, Any]]:
    beats: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for tid in selected_topics:
        topic = catalog.TOPIC_BY_ID.get(tid)
        if not topic:
            continue
        for b in topic.get("beats", []):
            key = b["name"].lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            beats.append(dict(b))

    for raw in custom_inputs:
        item = raw.strip()
        if not item:
            continue
        if item.startswith(("http://", "https://")):
            beats.append(
                {
                    "kind": "rss",
                    "name": item.split("/")[2][:32],
                    "config": {"url": item},
                    "priority": 1.25,
                }
            )
        elif "/" in item and " " not in item:
            beats.append(
                {
                    "kind": "github_repo",
                    "name": f"Repo: {item}",
                    "config": {"repos": [item]},
                    "priority": 1.3,
                }
            )
        else:
            kws = [t.strip().lower() for t in item.split(",") if t.strip()]
            if kws:
                beats.append(
                    {
                        "kind": "topic_query",
                        "name": f"Custom: {item[:28]}",
                        "config": {"keywords": kws},
                        "priority": 1.25,
                    }
                )
                beats.append(
                    {
                        "kind": "google_news",
                        "name": f"Google News: {item[:24]}",
                        "config": {"query": item, "limit": 4, "profile": "tech-news"},
                        "priority": 1.15,
                    }
                )

    has_hn = any(b.get("kind") == "hackernews" for b in beats)
    if not has_hn:
        beats.insert(
            0,
            {
                "kind": "hackernews",
                "name": "Hacker News Front Page",
                "config": {"limit": 12, "top_comments": 3, "min_score": 25, "profile": "tech-news"},
                "priority": 1.35,
            },
        )
    return beats


@app.get("/sample/audio.mp3")
def sample_audio(request: Request) -> Response:
    """Serve playable sample podcast audio before account creation."""
    eps = db.list_episodes()
    if not eps:
        seed_demo_if_empty(_base_url(request))
        eps = db.list_episodes()
    # Prefer the earliest seeded Ep 0 / Day 1 episode as the clean sample show
    sample_ep = eps[-1] if eps else None
    if not sample_ep or not sample_ep.get("audio_path"):
        raise HTTPException(status_code=404, detail="Sample episode unavailable.")
    return _range_file_response(Path(sample_ep["audio_path"]), "audio/mpeg", request)


@app.get("/playlist/{slug}", response_class=HTMLResponse)
def video_playlist_page(slug: str, request: Request) -> HTMLResponse:
    """Clean YouTube-style video playlist page hosting rendered waveform MP4 episodes."""
    user = db.get_user_by_playlist_slug(slug)
    settings = db.get_settings()
    token = settings.get("feed_token", "")
    base = _base_url(request)
    owner_name = f"{user['name']}'s " if user else ""
    eps = [e for e in db.list_episodes() if e.get("status") == "ready"]
    cards_html = []
    for i, ep in enumerate(eps, 1):
        vid_url = f"/episodes/{ep['id']}/video.mp4?token={token}"
        aud_url = f"/episodes/{ep['id']}/audio.mp3?token={token}"
        dur_m, dur_s = divmod(int(round(ep.get("duration_sec") or 0)), 60)
        if ep.get("video_path"):
            media = f'<video controls preload="metadata" src="{vid_url}" style="width:100%;border-radius:10px;background:#111;"></video>'
        else:
            media = f'<audio controls src="{aud_url}" style="width:100%;"></audio>'
        cards_html.append(
            f"""
            <article class="pl-card">
              <div class="pl-index">EP {i} · {dur_m:02d}:{dur_s:02d}</div>
              {media}
              <h2>{html.escape(ep['title'])}</h2>
              <p class="muted tiny">{html.escape(ep.get('adaptation_note') or 'Generated from your personal Beats & Connectors.')}</p>
              <div class="pl-links">
                <a href="/?ep={html.escape(ep['id'])}">Open in Studio &amp; Interrupt Host</a>
                <a href="/feedback/{html.escape(ep['id'])}?t={html.escape(token)}">Leave Voice Feedback</a>
              </div>
            </article>"""
        )

    rss_url = f"{base}/feed.xml?token={token}"
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{html.escape(owner_name)}{html.escape(settings.get('show_name', 'DeadDrop FM'))} · Video Playlist</title>
  <link rel="stylesheet" href="/static/styles.css">
</head>
<body class="playlist-page">
  <main class="playlist-shell">
    <div class="pl-header">
      <div>
        <div class="news-kicker">VIDEO PLAYLIST · {len(eps)} EPISODE{'S' if len(eps) != 1 else ''}</div>
        <h1 class="display-title">{html.escape(owner_name)}{html.escape(settings.get('show_name', 'DeadDrop FM'))}</h1>
        <p class="muted">Attach the YouTube custom connector on your Fly.io Sprite to sync every new MP4 straight to youtube.com.</p>
      </div>
      <div class="pl-header-actions">
        <a class="btn btn-primary" href="/">Open Studio</a>
        <a class="btn btn-secondary" href="{html.escape(rss_url)}">Copy / View RSS</a>
      </div>
    </div>
    <div class="pl-grid">
      {''.join(cards_html) or '<p class="muted">No episodes published yet.</p>'}
    </div>
  </main>
</body>
</html>"""
    )


@app.get("/api/catalog")
def api_catalog() -> dict[str, Any]:
    return {"topics": catalog.TOPIC_CATALOG}


@app.post("/api/auth/workos/start")
def api_workos_start(payload: WorkOSStartPayload, request: Request) -> dict[str, Any]:
    callback = f"{_base_url(request)}/api/auth/workos/callback"
    auth_url, state = workos.build_auth_redirect(callback, email_hint=payload.email)
    if auth_url:
        _OAUTH_STATES.add(state)
        return {"mode": "workos_live", "authorize_url": auth_url}
    return {
        "mode": "demo",
        "authorize_url": None,
        "message": "WorkOS connector not attached in this preview; using instant Demo AuthKit account.",
    }


@app.get("/api/auth/workos/callback")
def api_workos_callback(code: str = Query(default=""), state: str = Query(default="")) -> Response:
    if state not in _OAUTH_STATES:
        raise HTTPException(status_code=400, detail="Invalid OAuth state.")
    _OAUTH_STATES.discard(state)
    try:
        profile = workos.exchange_code(code)
    except ConnectorError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    user = db.upsert_user(
        email=profile["email"],
        name=profile["name"],
        workos_user_id=profile["workos_user_id"],
        auth_mode="workos_authkit",
    )
    sid = db.create_session(user["id"])
    resp = RedirectResponse(url="/", status_code=302)
    resp.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", max_age=86400 * 14)
    return resp


@app.post("/api/auth/demo")
def api_demo_auth(payload: DemoAuthPayload, response: Response) -> dict[str, Any]:
    name = payload.name.strip() or "Listener"
    email = payload.email.strip()
    if "@" not in email:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    user = db.upsert_user(
        email=email,
        name=name,
        workos_user_id=f"workos_demo_{email.lower().replace('@', '_').replace('.', '_')}",
        auth_mode="workos_demo",
    )
    sid = db.create_session(user["id"])
    response.set_cookie(SESSION_COOKIE, sid, httponly=True, samesite="lax", max_age=86400 * 14)
    return {"user": user}


@app.post("/api/auth/logout")
def api_logout(request: Request, response: Response) -> dict[str, Any]:
    db.delete_session(request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@app.post("/api/onboarding/complete")
def api_onboarding_complete(payload: OnboardingPayload, request: Request) -> dict[str, Any]:
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Create an account first via WorkOS.")

    beats = _beats_from_onboarding(payload.selected_topics, payload.custom_inputs)
    db.replace_beats(beats)

    patch: dict[str, Any] = {}
    if payload.show_name and payload.show_name.strip():
        patch["show_name"] = payload.show_name.strip()
    if payload.target_minutes and payload.target_minutes.strip():
        patch["target_minutes"] = payload.target_minutes.strip()
    if payload.host_tone and payload.host_tone.strip():
        patch["host_tone"] = payload.host_tone.strip()
    if patch:
        db.update_settings(patch)

    updated_user = db.update_user_preferences(
        user["id"],
        selected_topics=payload.selected_topics or ["hacker-news-daily"],
        enabled_connectors=payload.enabled_connectors or ["github", "box", "pinecone", "deepgram", "llm", "youtube"],
        onboarding_done=True,
    )

    run_id = f"run-{uuid.uuid4().hex[:8]}"
    base = _base_url(request)
    sid = request.cookies.get(SESSION_COOKIE)
    _ACTIVE_RUNS[run_id] = {"status": "running", "episode_id": None, "error": None}
    publish_yt = "youtube" in (updated_user["enabled_connectors"] if updated_user else [])

    def _worker() -> None:
        try:
            res = produce.generate_episode(
                run_id=run_id,
                base_url=base,
                render_video=True,
                user_id=user["id"],
                publish_youtube=publish_yt,
            )
            fresh_user = db.get_user_by_session(sid)
            pl = _playlist_info(base, fresh_user)
            _ACTIVE_RUNS[run_id] = {
                "status": "done",
                "episode_id": res["episode"]["id"],
                "warnings": res["warnings"],
                "engines": res["engines"],
                "rss_url": f"{base}/feed.xml?token={db.get_feed_token()}",
                "playlist_url": res.get("youtube_playlist_url") or pl["url"],
                "playlist_mode": res.get("youtube_mode") or pl["mode"],
            }
        except Exception as exc:
            db.log_run(run_id, None, "error", str(exc), level="error")
            _ACTIVE_RUNS[run_id] = {"status": "failed", "error": str(exc)}

    threading.Thread(target=_worker, daemon=True).start()
    pl = _playlist_info(base, updated_user)
    return {
        "run_id": run_id,
        "status": "running",
        "beats_count": len(beats),
        "rss_url": f"{base}/feed.xml?token={db.get_feed_token()}",
        "playlist_url": pl["url"],
        "playlist_mode": pl["mode"],
    }


@app.get("/api/bootstrap")
def api_bootstrap(request: Request) -> dict[str, Any]:
    base = _base_url(request)
    settings = db.get_settings()
    token = settings.get("feed_token", "")
    user = _current_user(request)
    eps = db.list_episodes()
    sample_ep = eps[-1] if eps else None
    pl = _playlist_info(base, user)
    return {
        "user": user,
        "catalog": catalog.TOPIC_CATALOG,
        "settings": {k: v for k, v in settings.items() if k != "feed_token"},
        "rss_url": f"{base}/feed.xml?token={token}",
        "playlist": pl,
        "sample_episode": {
            "id": sample_ep["id"],
            "title": sample_ep["title"],
            "duration_sec": sample_ep["duration_sec"],
            "audio_url": f"{base}/sample/audio.mp3",
            "cover_url": f"{base}/episodes/{sample_ep['id']}/cover.png?token={token}" if sample_ep.get("cover_path") else f"{base}/assets/cover_base.jpg",
        } if sample_ep else None,
        "feed_token": token,
        "episodes": eps,
        "beats": db.list_beats(),
        "brain": _brain_payload(),
        "connectors": _health_payload(),
    }


@app.get("/api/settings")
def api_get_settings() -> dict[str, str]:
    return {k: v for k, v in db.get_settings().items() if k != "feed_token"}


@app.patch("/api/settings")
def api_patch_settings(payload: SettingsPayload) -> dict[str, str]:
    updated = db.update_settings(payload.model_dump(exclude_none=True))
    return {k: v for k, v in updated.items() if k != "feed_token"}


@app.get("/api/beats")
def api_list_beats() -> list[dict[str, Any]]:
    return db.list_beats()


@app.post("/api/beats")
def api_save_beat(payload: BeatPayload) -> dict[str, Any]:
    allowed = (
        "github_starred",
        "github_repo",
        "rss",
        "topic_query",
        "box_inbox",
        "hackernews",
        "bluesky",
        "mastodon",
        "google_news",
        "gdelt",
        "reddit",
    )
    if payload.kind not in allowed:
        raise HTTPException(status_code=400, detail="Unsupported beat kind.")
    return db.upsert_beat(payload.model_dump())


@app.delete("/api/beats/{beat_id}")
def api_delete_beat(beat_id: str) -> dict[str, Any]:
    ok = db.delete_beat(beat_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Beat not found.")
    return {"deleted": True, "id": beat_id}


@app.get("/api/episodes")
def api_list_episodes() -> list[dict[str, Any]]:
    return db.list_episodes()


@app.get("/api/episodes/{episode_id}")
def api_get_episode(episode_id: str) -> dict[str, Any]:
    ep = db.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found.")
    return ep


@app.post("/api/episodes/{episode_id}/publish-youtube")
def api_publish_youtube(episode_id: str, request: Request) -> dict[str, Any]:
    ep = db.get_episode(episode_id)
    if not ep:
        raise HTTPException(status_code=404, detail="Episode not found.")
    mp4 = Path(ep["video_path"]) if ep.get("video_path") else None
    if not mp4 or not mp4.exists():
        raise HTTPException(status_code=404, detail="MP4 not rendered yet for this episode.")
    token = db.get_feed_token()
    desc = rss.build_shownotes_markdown(ep, _base_url(request), token)
    res = youtube.upload_to_playlist(mp4, ep["title"], desc)
    if res.get("video_id"):
        db.update_episode_artifacts(episode_id, youtube_video_id=res["video_id"])
    return res


@app.post("/api/feedback")
def api_post_feedback(payload: FeedbackPayload) -> dict[str, Any]:
    try:
        return feedback.record_feedback(
            episode_id=payload.episode_id,
            segment_id=payload.segment_id,
            source=payload.source,
            vote=payload.vote,
            note_text=payload.note_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/feedback/voice")
async def api_voice_feedback(
    episode_id: str = Form(...),
    segment_id: str | None = Form(default=None),
    token: str | None = Form(default=None),
    audio: UploadFile = File(...),
) -> dict[str, Any]:
    if token:
        _check_token(token, allow_empty_in_studio=True)
    raw = await audio.read()
    try:
        return feedback.record_voice_feedback(
            episode_id=episode_id,
            segment_id=segment_id,
            audio_bytes=raw,
            content_type=audio.content_type or "audio/webm",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/interrupt")
async def api_interrupt_host(
    episode_id: str = Form(...),
    timestamp_ms: int = Form(default=0),
    question_text: str | None = Form(default=None),
    audio: UploadFile | None = File(default=None),
) -> dict[str, Any]:
    raw = await audio.read() if audio else None
    ctype = audio.content_type if audio else "audio/webm"
    try:
        return feedback.handle_interrupt(
            episode_id=episode_id,
            timestamp_ms=timestamp_ms,
            audio_bytes=raw,
            question_text=question_text,
            content_type=ctype or "audio/webm",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


_ACTIVE_RUNS: dict[str, dict[str, Any]] = {}


@app.post("/api/produce")
def api_produce(request: Request, render_video: bool = True) -> dict[str, Any]:
    run_id = f"run-{uuid.uuid4().hex[:8]}"
    base = _base_url(request)
    _ACTIVE_RUNS[run_id] = {"status": "running", "episode_id": None, "error": None}

    def _worker() -> None:
        try:
            res = produce.generate_episode(
                run_id=run_id,
                base_url=base,
                render_video=render_video,
            )
            _ACTIVE_RUNS[run_id] = {
                "status": "done",
                "episode_id": res["episode"]["id"],
                "warnings": res["warnings"],
                "engines": res["engines"],
            }
        except Exception as exc:
            db.log_run(run_id, None, "error", str(exc), level="error")
            _ACTIVE_RUNS[run_id] = {"status": "failed", "error": str(exc)}

    threading.Thread(target=_worker, daemon=True).start()
    return {"run_id": run_id, "status": "running"}


@app.get("/api/runs/{run_id}/stream")
async def api_stream_run(run_id: str) -> StreamingResponse:
    async def _gen():
        seen_id = 0
        for _ in range(180):
            logs = db.list_run_logs(run_id=run_id, limit=100)
            for row in logs:
                if row["id"] > seen_id:
                    seen_id = row["id"]
                    yield f"data: {json.dumps({'type': 'log', **row})}\n\n"
            state = _ACTIVE_RUNS.get(run_id)
            if state and state["status"] in ("done", "failed"):
                yield f"data: {json.dumps({'type': 'status', **state})}\n\n"
                return
            await asyncio.sleep(0.35)

    return StreamingResponse(_gen(), media_type="text/event-stream")


def _brain_payload() -> dict[str, Any]:
    return {
        "topic_weights": db.list_topic_weights(),
        "storylines": db.list_storylines(),
        "pending_feedback": db.list_feedback(pending_only=True, limit=25),
        "recent_feedback": db.list_feedback(pending_only=False, limit=25),
        "recent_logs": db.list_run_logs(limit=20),
    }


@app.get("/api/brain")
def api_brain() -> dict[str, Any]:
    return _brain_payload()


def _health_payload() -> dict[str, Any]:
    discovered = discover_connectors()
    pings = {
        "workos": workos.ping(),
        "github": github.ping(),
        "box": box.ping(),
        "pinecone": pinecone.ping(),
        "deepgram": deepgram.ping(),
        "llm": llm.ping(),
        "youtube": youtube.ping(),
    }
    items = []
    for name, info in discovered.items():
        items.append(
            {
                "provider": name,
                "mode": info.mode,
                "source": info.source,
                "allowed_paths": info.allowed_paths,
                "gateway_configured": bool(info.gateway_base_url),
                "ping": pings.get(name, {}),
            }
        )
    return {
        "audit": env_secret_audit(),
        "connectors": items,
    }


@app.get("/api/health/connectors")
def api_health_connectors() -> dict[str, Any]:
    return _health_payload()


@app.get("/healthz")
def healthz() -> PlainTextResponse:
    return PlainTextResponse("ok")


@app.get("/favicon.ico")
def favicon_empty() -> Response:
    return Response(status_code=204)
