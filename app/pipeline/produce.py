"""End-to-end episode production orchestrator with Sprites keep-awake lease."""

from __future__ import annotations

import http.client
import json
import socket
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app import db
from app.config import EPISODES_DIR, SPRITE_SOCK, get_mock_mode, get_public_base_url
from app.connectors import box, pinecone, youtube
from app.connectors.base import ConnectorError
from app.pipeline import audio, ingest, rank, rss, scriptwriter, video


class _UnixSocketHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str) -> None:
        super().__init__("localhost")
        self.socket_path = socket_path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(3.0)
        self.sock.connect(self.socket_path)


@contextmanager
def sprite_keep_awake_lease(task_name: str = "deaddrop-produce") -> Iterator[bool]:
    """Hold a Sprites keep-awake lease while rendering so auto-sleep doesn't pause mid-job."""
    held = False
    if SPRITE_SOCK.exists():
        try:
            conn = _UnixSocketHTTPConnection(str(SPRITE_SOCK))
            conn.request(
                "PUT",
                "/v1/tasks",
                body=json.dumps({"name": task_name, "active": True}),
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            resp.read()
            held = resp.status < 300
            conn.close()
        except OSError:
            held = False
    try:
        yield held
    finally:
        if held and SPRITE_SOCK.exists():
            try:
                conn = _UnixSocketHTTPConnection(str(SPRITE_SOCK))
                conn.request("DELETE", "/v1/tasks")
                conn.getresponse().read()
                conn.close()
            except OSError:
                pass


def generate_episode(
    *,
    episode_id: str | None = None,
    run_id: str | None = None,
    base_url: str | None = None,
    render_video: bool = True,
    max_stories: int | None = None,
    user_id: str | None = None,
    publish_youtube: bool = True,
) -> dict[str, Any]:
    """Execute full ingest -> rank -> script -> TTS/ffmpeg -> MP4 -> Box -> Pinecone -> YouTube pipeline."""
    run_id = run_id or f"run-{uuid.uuid4().hex[:8]}"
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    episode_id = episode_id or f"ep-{stamp}-{uuid.uuid4().hex[:4]}"
    settings = db.get_settings()
    if max_stories is None:
        try:
            target_min = int(settings.get("target_minutes", "7") or "7")
        except ValueError:
            target_min = 7
        max_stories = 6 if target_min <= 5 else (10 if target_min >= 9 else 8)
    token = settings.get("feed_token", "")
    public_url = get_public_base_url(base_url or "http://localhost:8080")
    ep_dir = EPISODES_DIR / episode_id

    with sprite_keep_awake_lease() as lease_held:
        db.log_run(
            run_id,
            episode_id,
            "start",
            f"Starting production ({'keep-awake lease held' if lease_held else 'local runtime'})",
        )

        # 1. Ingest
        candidates, warnings = ingest.collect_candidates(
            run_id=run_id, episode_id=episode_id, mock_mode=get_mock_mode()
        )
        if not candidates:
            db.log_run(run_id, episode_id, "ingest", "No external items; using fallback station note", level="warn")
            candidates = [
                {
                    "source": "internal",
                    "beat_id": None,
                    "title": "Quiet morning across your Beats",
                    "summary": "All watched feeds were quiet today, so Maya & Devon review your active storylines.",
                    "url": public_url,
                    "tags": ["station-note"],
                }
            ]

        # 2. Rank + storyline threads + pending feedback
        stories, pending_fb = rank.select_stories(candidates, max_stories=max_stories)
        db.log_run(
            run_id,
            episode_id,
            "rank",
            f"Selected {len(stories)} story(ies); incorporating {len(pending_fb)} pending feedback item(s)",
        )

        # 3. Script
        script, llm_engine = scriptwriter.build_episode_script(stories, pending_fb, settings)
        db.log_run(run_id, episode_id, "script", f"Drafted 2-host script via {llm_engine}")

        # 4. Cover art + Audio mastering
        cover_path = audio.render_episode_cover(
            episode_id=episode_id,
            title=script["title"],
            show_name=settings.get("show_name", "DeadDrop FM"),
            out_path=ep_dir / "cover.png",
        )
        mp3_path, enriched_segments, duration_sec, tts_engine = audio.synthesize_episode_audio(
            ep_dir, script, settings
        )
        db.log_run(
            run_id,
            episode_id,
            "audio",
            f"Mastered {duration_sec:.1f}s MP3 via {tts_engine} ({len(enriched_segments)} segments)",
        )

        # 5. Optional YouTube waveform MP4
        mp4_path_str: str | None = None
        if render_video:
            mp4 = video.render_waveform_mp4(
                mp3_path,
                ep_dir / "episode.mp4",
                show_name=settings.get("show_name", "DeadDrop FM"),
                episode_title=script["title"],
            )
            if mp4:
                mp4_path_str = str(mp4)
                db.log_run(run_id, episode_id, "video", "Rendered 1280x720 YouTube waveform MP4")

        # Persist segments + episode
        host_names = [settings.get("host_a_name", "Maya"), settings.get("host_b_name", "Devon")]
        seg_records = []
        for seg in enriched_segments:
            seg_records.append(
                {
                    **seg,
                    "id": f"{episode_id}-s{seg['seq']}",
                    "episode_id": episode_id,
                }
            )

        ep_record = {
            "id": episode_id,
            "title": script["title"],
            "summary_md": script.get("summary_md", ""),
            "adaptation_note": script.get("adaptation_note") or "",
            "status": "ready",
            "duration_sec": duration_sec,
            "audio_path": str(mp3_path),
            "video_path": mp4_path_str,
            "cover_path": str(cover_path),
            "box_audio_file_id": None,
            "box_notes_file_id": None,
            "youtube_video_id": None,
            "hosts": host_names,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        db.save_episode_with_segments(ep_record, seg_records)

        # Write show notes markdown
        notes_md = rss.build_shownotes_markdown(
            {**ep_record, "segments": seg_records}, public_url, token
        )
        notes_path = ep_dir / "shownotes.md"
        notes_path.write_text(notes_md, encoding="utf-8")

        # 6. Box archive upload (honors upload/files/content + attributes-first quirk)
        try:
            box_audio_id = box.upload_archive_file(mp3_path, f"{episode_id}.mp3", "audio/mpeg")
            box_notes_id = box.upload_archive_file(notes_path, f"{episode_id}-notes.md", "text/markdown")
            db.update_episode_artifacts(
                episode_id,
                box_audio_file_id=box_audio_id,
                box_notes_file_id=box_notes_id,
            )
            db.log_run(run_id, episode_id, "box", f"Archived MP3 + show notes to Box ({box_audio_id})")
        except ConnectorError as exc:
            db.log_run(run_id, episode_id, "box", f"Box archive skipped: {exc}", level="warn")

        # 7. Storyline tracking + Pinecone memory upsert
        for seg in seg_records:
            sk = seg.get("storyline_key")
            summary_txt = " ".join(t["text"] for t in seg.get("transcript", []))[:300]
            if sk:
                db.upsert_storyline(sk, seg["headline"], summary_txt, episode_id)
            pinecone.upsert_record(
                "segments",
                seg["id"],
                f"{seg['headline']}. {summary_txt}",
                {
                    "episode_id": episode_id,
                    "headline": seg["headline"],
                    "storyline_key": sk or "",
                    "tags": seg.get("topic_tags") or [],
                },
            )
        db.log_run(run_id, episode_id, "pinecone", "Updated storyline memory & segment embeddings")

        # 7b. YouTube Playlist auto-publish (live when custom YouTube connector is attached)
        yt_playlist_url = settings.get("youtube_playlist_url") or None
        yt_mode = "local_preview"
        if publish_youtube and mp4_path_str:
            try:
                yt_res = youtube.upload_to_playlist(
                    Path(mp4_path_str),
                    script["title"],
                    notes_md,
                    playlist_id=settings.get("youtube_playlist_id") or None,
                )
                if yt_res.get("uploaded") and yt_res.get("playlist_url"):
                    yt_mode = "youtube_live"
                    yt_playlist_url = yt_res["playlist_url"]
                    db.update_episode_artifacts(episode_id, youtube_video_id=yt_res.get("video_id"))
                    db.update_settings(
                        {
                            "youtube_playlist_id": yt_res.get("playlist_id") or "",
                            "youtube_playlist_url": yt_playlist_url,
                        }
                    )
                    if user_id:
                        db.update_user_preferences(
                            user_id,
                            youtube_playlist_id=yt_res.get("playlist_id") or "",
                            youtube_playlist_url=yt_playlist_url,
                        )
                    db.log_run(run_id, episode_id, "youtube", f"Published to YouTube playlist: {yt_playlist_url}")
                else:
                    db.log_run(
                        run_id,
                        episode_id,
                        "youtube",
                        "MP4 added to local video playlist (attach YouTube connector for live youtube.com URL)",
                    )
            except ConnectorError as exc:
                db.log_run(run_id, episode_id, "youtube", f"YouTube upload skipped: {exc}", level="warn")

        # 8. Mark pending feedback applied (visible proof loop!)
        if pending_fb:
            db.mark_feedback_applied([f["id"] for f in pending_fb], episode_id)
            db.log_run(
                run_id,
                episode_id,
                "feedback",
                f"Applied {len(pending_fb)} listener feedback item(s) in this episode",
            )

        db.log_run(run_id, episode_id, "done", f"Episode {episode_id} live on /feed.xml & playlist")
        return {
            "run_id": run_id,
            "episode": db.get_episode(episode_id),
            "warnings": warnings,
            "engines": {"llm": llm_engine, "tts": tts_engine},
            "youtube_playlist_url": yt_playlist_url,
            "youtube_mode": yt_mode,
        }


if __name__ == "__main__":
    db.init_db()
    res = generate_episode()
    ep = res["episode"]
    print(f"Produced {ep['id']}: {ep['title']} ({ep['duration_sec']}s)")
