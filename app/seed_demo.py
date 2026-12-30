"""Seed a realistic Day 1 episode + pending feedback so the demo immediately shows adaptation."""

from __future__ import annotations

from app import db
from app.config import EPISODES_DIR, ensure_dirs
from app.feedback import record_feedback
from app.pipeline import audio, rss, video


def seed_demo_if_empty(base_url: str = "http://localhost:8080") -> bool:
    ensure_dirs()
    db.init_db()
    if db.list_episodes():
        return False

    settings = db.get_settings()
    token = settings.get("feed_token", "")
    ep_id = "ep-2026-12-28-am"
    ep_dir = EPISODES_DIR / ep_id

    script = {
        "title": "Dec 28 · Sleeping MicroVMs & CSS Tweaks",
        "summary_md": (
            "- **Sprites 2.0 Launch: Persistent Linux Computers for Agents** (fly-sprites, firecracker)\n"
            "- **SQLite WAL on Cloud Volumes** (sqlite, wal)\n"
            "- **Minor CSS utility v4.2.0 patch notes** (css-styling, frontend)"
        ),
        "adaptation_note": "",
        "segments": [
            {
                "headline": "Cold Open & Frequency Check",
                "beat_id": None,
                "topic_tags": ["station-intro"],
                "source_urls": [],
                "storyline_key": None,
                "turns": [
                    {
                        "speaker": "a",
                        "text": "Welcome to DeadDrop FM, your personal pirate radio briefing hosted on a sleeping Fly.io Sprite.",
                    },
                    {
                        "speaker": "b",
                        "text": "I'm Devon. That's Maya. Zero API keys live on this box, so let's dive into your Beats.",
                    },
                ],
            },
            {
                "headline": "Sprites 2.0 brings persistent ext4 & Connectors",
                "beat_id": "beat-gh-sprites",
                "topic_tags": ["fly-sprites", "firecracker", "security"],
                "source_urls": ["https://fly.io/sprites/"],
                "storyline_key": "sprites-2-evolution",
                "turns": [
                    {
                        "speaker": "a",
                        "text": "First up: Sprites 2.0 hit general availability with copy-on-write checkpoints, systemd, and connector gateways.",
                    },
                    {
                        "speaker": "b",
                        "text": "Which means our own code can call GitHub, Box, Pinecone, and Deepgram without ever touching a raw secret.",
                    },
                ],
            },
            {
                "headline": "SQLite WAL tuning for single-writer agent boxes",
                "beat_id": "beat-topic-sqlite",
                "topic_tags": ["sqlite", "wal", "local-first"],
                "source_urls": ["https://sqlite.org/wal.html"],
                "storyline_key": "sqlite-wal-ops",
                "turns": [
                    {
                        "speaker": "a",
                        "text": "Developers on your starred feed are pairing WAL-mode SQLite directly on persistent Sprite disks instead of spinning up Postgres.",
                    },
                    {
                        "speaker": "b",
                        "text": "For a personal agent with one listener, SQLite on durable ext4 is wildly hard to beat.",
                    },
                ],
            },
            {
                "headline": "Minor CSS utility v4.2.0 margin patch notes",
                "beat_id": "beat-rss-hn",
                "topic_tags": ["css-styling", "frontend"],
                "source_urls": ["https://news.ycombinator.com/"],
                "storyline_key": None,
                "turns": [
                    {
                        "speaker": "a",
                        "text": "Quick note from Hacker News: a minor CSS helper library bumped a sub-pixel rounding rule for margin classes.",
                    },
                    {
                        "speaker": "b",
                        "text": "Riveting stuff. Tell us in your show notes if you want us to skip minor stylesheet bumps.",
                    },
                ],
            },
        ],
    }

    cover = audio.render_episode_cover(ep_id, script["title"], settings["show_name"], ep_dir / "cover.png")
    mp3, segs, dur, _ = audio.synthesize_episode_audio(ep_dir, script, settings)
    mp4 = video.render_waveform_mp4(
        mp3,
        ep_dir / "episode.mp4",
        show_name=settings["show_name"],
        episode_title=script["title"],
    )

    seg_records = [{**s, "id": f"{ep_id}-s{s['seq']}", "episode_id": ep_id} for s in segs]
    ep_record = {
        "id": ep_id,
        "title": script["title"],
        "summary_md": script["summary_md"],
        "adaptation_note": "",
        "status": "ready",
        "duration_sec": dur,
        "audio_path": str(mp3),
        "video_path": str(mp4) if mp4 else None,
        "cover_path": str(cover),
        "box_audio_file_id": f"mock-box-{ep_id}.mp3",
        "box_notes_file_id": f"mock-box-{ep_id}-notes.md",
        "youtube_video_id": None,
        "hosts": [settings["host_a_name"], settings["host_b_name"]],
        "created_at": "2026-12-28T06:30:00+00:00",
    }
    db.save_episode_with_segments(ep_record, seg_records)
    (ep_dir / "shownotes.md").write_text(
        rss.build_shownotes_markdown({**ep_record, "segments": seg_records}, base_url, token),
        encoding="utf-8",
    )

    # Seed storyline memory so the next generated episode links seamlessly
    db.upsert_storyline(
        "sprites-2-evolution",
        "Sprites 2.0 & Zero-Key Agents",
        "Covered GA launch of persistent ext4 disks, systemd, checkpoints, and Sprites connectors.",
        ep_id,
    )
    db.upsert_storyline(
        "sqlite-wal-ops",
        "SQLite WAL on Persistent MicroVMs",
        "Explored running WAL-mode SQLite directly on durable Sprite disks for solo agents.",
        ep_id,
    )

    # Seed realistic pending listener feedback from Pocket Casts show notes
    record_feedback(
        episode_id=ep_id,
        segment_id=f"{ep_id}-s3",
        source="rss_link",
        vote=-1,
        note_text="Skip minor CSS patches and go deeper on SQLite internals and Firecracker checkpoints.",
    )
    record_feedback(
        episode_id=ep_id,
        segment_id=f"{ep_id}-s2",
        source="voice_note",
        vote=1,
        note_text="More on SQLite WAL benchmarks and zero-secret connector security.",
    )
    db.log_run(
        "run-seed",
        ep_id,
        "done",
        "Seeded Day 1 demo episode + 2 pending listener feedback items (hit Generate Next Episode to see adaptation!)",
    )
    return True


if __name__ == "__main__":
    created = seed_demo_if_empty()
    print("Seeded demo episode." if created else "Episodes already exist; skipping seed.")
