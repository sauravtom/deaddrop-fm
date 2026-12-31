"""SQLite persistence layer (WAL mode) stored on the Sprite's durable ext4 disk."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from app.config import DB_PATH, ensure_dirs, generate_feed_token

_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS beats (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN (
    'github_starred','github_repo','rss','topic_query','box_inbox',
    'hackernews','bluesky','mastodon','google_news','gdelt','reddit'
  )),
  name TEXT NOT NULL,
  config_json TEXT NOT NULL,
  priority REAL DEFAULT 1.0,
  enabled INTEGER DEFAULT 1,
  last_polled_at TEXT,
  last_status TEXT
);

CREATE TABLE IF NOT EXISTS episodes (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  summary_md TEXT NOT NULL,
  adaptation_note TEXT,
  status TEXT NOT NULL,
  duration_sec REAL DEFAULT 0,
  audio_path TEXT,
  video_path TEXT,
  cover_path TEXT,
  box_audio_file_id TEXT,
  box_notes_file_id TEXT,
  youtube_video_id TEXT,
  hosts_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
  id TEXT PRIMARY KEY,
  episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  beat_id TEXT REFERENCES beats(id) ON DELETE SET NULL,
  headline TEXT NOT NULL,
  topic_tags_json TEXT NOT NULL,
  source_urls_json TEXT NOT NULL,
  storyline_key TEXT,
  start_ms INTEGER NOT NULL,
  end_ms INTEGER NOT NULL,
  transcript_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback (
  id TEXT PRIMARY KEY,
  episode_id TEXT NOT NULL REFERENCES episodes(id) ON DELETE CASCADE,
  segment_id TEXT REFERENCES segments(id) ON DELETE SET NULL,
  source TEXT NOT NULL,
  vote INTEGER,
  note_text TEXT,
  derived_rules_json TEXT,
  applied_in_episode_id TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topic_weights (
  topic TEXT PRIMARY KEY,
  weight REAL NOT NULL DEFAULT 0.0,
  votes_up INTEGER NOT NULL DEFAULT 0,
  votes_down INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS storylines (
  storyline_key TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  summary TEXT NOT NULL,
  episode_ids_json TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT,
  episode_id TEXT,
  stage TEXT NOT NULL,
  level TEXT NOT NULL,
  message TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  workos_user_id TEXT UNIQUE,
  email TEXT NOT NULL,
  name TEXT NOT NULL,
  auth_mode TEXT NOT NULL DEFAULT 'demo',
  feed_token TEXT NOT NULL,
  playlist_slug TEXT NOT NULL,
  youtube_playlist_id TEXT,
  youtube_playlist_url TEXT,
  selected_topics_json TEXT NOT NULL DEFAULT '[]',
  enabled_connectors_json TEXT NOT NULL DEFAULT '["github","box","pinecone","deepgram","llm","youtube","workos"]',
  onboarding_done INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  session_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "show_name": "DeadDrop FM",
    "show_tagline": "Personal morning intelligence, zero keys on disk.",
    "show_author": "Maya & Devon · DeadDrop FM",
    "target_minutes": "4",
    "host_tone": "Sharp, witty tech duo",
    "host_a_name": "Maya",
    "host_a_voice": "aura-2-thalia-en",
    "host_b_name": "Devon",
    "host_b_voice": "aura-2-apollo-en",
    "cron_schedule": "0 1 * * *",
    "youtube_playlist_id": "",
    "youtube_playlist_url": "",
}

DEFAULT_BEATS = [
    (
        "beat-gh-sprites",
        "github_repo",
        "Fly.io & MicroVMs",
        {"repos": ["superfly/sprites-docs", "firecracker-microvm/firecracker"]},
        1.25,
    ),
    (
        "beat-gh-stars",
        "github_starred",
        "GitHub Starred Releases",
        {"limit": 8},
        1.0,
    ),
    (
        "beat-rss-hn",
        "rss",
        "Hacker News Frontpage",
        {"url": "https://hnrss.org/frontpage?count=12"},
        1.0,
    ),
    (
        "beat-box-inbox",
        "box_inbox",
        "Box Reading List",
        {"folder_name": "/DeadDrop/Inbox"},
        1.15,
    ),
    (
        "beat-topic-sqlite",
        "topic_query",
        "SQLite & Local-First",
        {"keywords": ["sqlite", "wal", "local-first", "litestream", "sync"]},
        1.1,
    ),
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str = "id") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(DB_PATH), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    with _LOCK:
        conn = _connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='beats'"
        ).fetchone()
        if row and row[0] and "hackernews" not in row[0]:
            conn.executescript(
                """
                PRAGMA foreign_keys=OFF;
                CREATE TABLE beats_new (
                  id TEXT PRIMARY KEY,
                  kind TEXT NOT NULL CHECK(kind IN (
                    'github_starred','github_repo','rss','topic_query','box_inbox',
                    'hackernews','bluesky','mastodon','google_news','gdelt','reddit'
                  )),
                  name TEXT NOT NULL,
                  config_json TEXT NOT NULL,
                  priority REAL DEFAULT 1.0,
                  enabled INTEGER DEFAULT 1,
                  last_polled_at TEXT,
                  last_status TEXT
                );
                INSERT INTO beats_new SELECT * FROM beats;
                DROP TABLE beats;
                ALTER TABLE beats_new RENAME TO beats;
                PRAGMA foreign_keys=ON;
                """
            )
        for key, value in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                (key, value),
            )
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
            ("feed_token", generate_feed_token()),
        )
        count = conn.execute("SELECT COUNT(*) FROM beats").fetchone()[0]
        if count == 0:
            for beat_id, kind, name, cfg, priority in DEFAULT_BEATS:
                conn.execute(
                    """
                    INSERT INTO beats(id, kind, name, config_json, priority, enabled)
                    VALUES (?, ?, ?, ?, ?, 1)
                    """,
                    (beat_id, kind, name, json.dumps(cfg), priority),
                )


def get_settings() -> dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


def update_settings(patch: dict[str, Any]) -> dict[str, str]:
    allowed = set(DEFAULT_SETTINGS.keys()) | {"feed_token"}
    with get_conn() as conn:
        for k, v in patch.items():
            if k in allowed and v is not None:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, str(v)),
                )
    return get_settings()


def get_feed_token() -> str:
    return get_settings().get("feed_token", "")


def list_beats(enabled_only: bool = False) -> list[dict[str, Any]]:
    query = "SELECT * FROM beats"
    if enabled_only:
        query += " WHERE enabled = 1"
    query += " ORDER BY priority DESC, name ASC"
    with get_conn() as conn:
        rows = conn.execute(query).fetchall()
    return [_row_to_beat(r) for r in rows]


def _row_to_beat(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"],
        "kind": r["kind"],
        "name": r["name"],
        "config": json.loads(r["config_json"] or "{}"),
        "priority": r["priority"],
        "enabled": bool(r["enabled"]),
        "last_polled_at": r["last_polled_at"],
        "last_status": r["last_status"],
    }


def upsert_beat(beat: dict[str, Any]) -> dict[str, Any]:
    beat_id = beat.get("id") or new_id("beat")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO beats(id, kind, name, config_json, priority, enabled)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              kind=excluded.kind,
              name=excluded.name,
              config_json=excluded.config_json,
              priority=excluded.priority,
              enabled=excluded.enabled
            """,
            (
                beat_id,
                beat["kind"],
                beat["name"],
                json.dumps(beat.get("config") or {}),
                float(beat.get("priority", 1.0)),
                1 if beat.get("enabled", True) else 0,
            ),
        )
        row = conn.execute("SELECT * FROM beats WHERE id = ?", (beat_id,)).fetchone()
    return _row_to_beat(row)


def mark_beat_polled(beat_id: str, status: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE beats SET last_polled_at=?, last_status=? WHERE id=?",
            (utc_now_iso(), status, beat_id),
        )


def delete_beat(beat_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM beats WHERE id=?", (beat_id,))
        return cur.rowcount > 0


def list_episodes() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM episodes ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            segs = conn.execute(
                "SELECT * FROM segments WHERE episode_id=? ORDER BY seq ASC", (r["id"],)
            ).fetchall()
            fb_count = conn.execute(
                "SELECT COUNT(*) FROM feedback WHERE episode_id=?", (r["id"],)
            ).fetchone()[0]
            out.append(_row_to_episode(r, segs, fb_count))
        return out


def get_episode(episode_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM episodes WHERE id=?", (episode_id,)).fetchone()
        if not r:
            return None
        segs = conn.execute(
            "SELECT * FROM segments WHERE episode_id=? ORDER BY seq ASC", (episode_id,)
        ).fetchall()
        fb_rows = conn.execute(
            "SELECT * FROM feedback WHERE episode_id=? ORDER BY created_at DESC",
            (episode_id,),
        ).fetchall()
        ep = _row_to_episode(r, segs, len(fb_rows))
        ep["feedback"] = [_row_to_feedback(f) for f in fb_rows]
        return ep


def _row_to_episode(
    r: sqlite3.Row, segs: list[sqlite3.Row], feedback_count: int
) -> dict[str, Any]:
    return {
        "id": r["id"],
        "title": r["title"],
        "summary_md": r["summary_md"],
        "adaptation_note": r["adaptation_note"],
        "status": r["status"],
        "duration_sec": r["duration_sec"],
        "audio_path": r["audio_path"],
        "video_path": r["video_path"],
        "cover_path": r["cover_path"],
        "box_audio_file_id": r["box_audio_file_id"],
        "box_notes_file_id": r["box_notes_file_id"],
        "youtube_video_id": r["youtube_video_id"],
        "hosts": json.loads(r["hosts_json"] or "[]"),
        "created_at": r["created_at"],
        "feedback_count": feedback_count,
        "segments": [
            {
                "id": s["id"],
                "episode_id": s["episode_id"],
                "seq": s["seq"],
                "beat_id": s["beat_id"],
                "headline": s["headline"],
                "topic_tags": json.loads(s["topic_tags_json"] or "[]"),
                "source_urls": json.loads(s["source_urls_json"] or "[]"),
                "storyline_key": s["storyline_key"],
                "start_ms": s["start_ms"],
                "end_ms": s["end_ms"],
                "transcript": json.loads(s["transcript_json"] or "[]"),
            }
            for s in segs
        ],
    }


def _row_to_feedback(f: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": f["id"],
        "episode_id": f["episode_id"],
        "segment_id": f["segment_id"],
        "source": f["source"],
        "vote": f["vote"],
        "note_text": f["note_text"],
        "derived_rules": json.loads(f["derived_rules_json"] or "{}"),
        "applied_in_episode_id": f["applied_in_episode_id"],
        "created_at": f["created_at"],
    }


def save_episode_with_segments(
    episode: dict[str, Any], segments: list[dict[str, Any]]
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO episodes(
              id, title, summary_md, adaptation_note, status, duration_sec,
              audio_path, video_path, cover_path, box_audio_file_id,
              box_notes_file_id, youtube_video_id, hosts_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              title=excluded.title,
              summary_md=excluded.summary_md,
              adaptation_note=excluded.adaptation_note,
              status=excluded.status,
              duration_sec=excluded.duration_sec,
              audio_path=excluded.audio_path,
              video_path=excluded.video_path,
              cover_path=excluded.cover_path,
              box_audio_file_id=excluded.box_audio_file_id,
              box_notes_file_id=excluded.box_notes_file_id,
              youtube_video_id=excluded.youtube_video_id,
              hosts_json=excluded.hosts_json
            """,
            (
                episode["id"],
                episode["title"],
                episode["summary_md"],
                episode.get("adaptation_note"),
                episode["status"],
                float(episode.get("duration_sec", 0)),
                episode.get("audio_path"),
                episode.get("video_path"),
                episode.get("cover_path"),
                episode.get("box_audio_file_id"),
                episode.get("box_notes_file_id"),
                episode.get("youtube_video_id"),
                json.dumps(episode.get("hosts") or []),
                episode.get("created_at") or utc_now_iso(),
            ),
        )
        conn.execute("DELETE FROM segments WHERE episode_id=?", (episode["id"],))
        for seg in segments:
            conn.execute(
                """
                INSERT INTO segments(
                  id, episode_id, seq, beat_id, headline, topic_tags_json,
                  source_urls_json, storyline_key, start_ms, end_ms, transcript_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    seg["id"],
                    episode["id"],
                    int(seg["seq"]),
                    seg.get("beat_id"),
                    seg["headline"],
                    json.dumps(seg.get("topic_tags") or []),
                    json.dumps(seg.get("source_urls") or []),
                    seg.get("storyline_key"),
                    int(seg.get("start_ms", 0)),
                    int(seg.get("end_ms", 0)),
                    json.dumps(seg.get("transcript") or []),
                ),
            )


def update_episode_artifacts(episode_id: str, **fields: Any) -> None:
    allowed = {
        "box_audio_file_id",
        "box_notes_file_id",
        "youtube_video_id",
        "video_path",
        "status",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    cols = ", ".join(f"{k}=?" for k in updates)
    vals = list(updates.values()) + [episode_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE episodes SET {cols} WHERE id=?", vals)


def add_feedback(
    episode_id: str,
    segment_id: str | None,
    source: str,
    vote: int | None,
    note_text: str | None,
    derived_rules: dict[str, Any],
) -> dict[str, Any]:
    fid = new_id("fb")
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO feedback(
              id, episode_id, segment_id, source, vote, note_text,
              derived_rules_json, applied_in_episode_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                fid,
                episode_id,
                segment_id,
                source,
                vote,
                note_text,
                json.dumps(derived_rules),
                now,
            ),
        )
        # Update aggregate topic weights
        for topic in derived_rules.get("boost", []):
            _bump_topic(conn, topic, +0.45, up=1, down=0, now=now)
        for topic in derived_rules.get("mute", []):
            _bump_topic(conn, topic, -0.55, up=0, down=1, now=now)
        row = conn.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone()
    return _row_to_feedback(row)


def _bump_topic(
    conn: sqlite3.Connection, topic: str, delta: float, up: int, down: int, now: str
) -> None:
    norm = topic.strip().lower()
    if not norm:
        return
    row = conn.execute(
        "SELECT weight, votes_up, votes_down FROM topic_weights WHERE topic=?", (norm,)
    ).fetchone()
    if row:
        new_w = max(-2.0, min(2.0, float(row["weight"]) + delta))
        conn.execute(
            "UPDATE topic_weights SET weight=?, votes_up=?, votes_down=?, updated_at=? WHERE topic=?",
            (new_w, row["votes_up"] + up, row["votes_down"] + down, now, norm),
        )
    else:
        conn.execute(
            "INSERT INTO topic_weights(topic, weight, votes_up, votes_down, updated_at) VALUES (?, ?, ?, ?, ?)",
            (norm, max(-2.0, min(2.0, delta)), up, down, now),
        )


def list_feedback(pending_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
    query = "SELECT * FROM feedback"
    if pending_only:
        query += " WHERE applied_in_episode_id IS NULL"
    query += " ORDER BY created_at DESC LIMIT ?"
    with get_conn() as conn:
        rows = conn.execute(query, (limit,)).fetchall()
    return [_row_to_feedback(r) for r in rows]


def mark_feedback_applied(feedback_ids: list[str], episode_id: str) -> None:
    if not feedback_ids:
        return
    placeholders = ",".join("?" for _ in feedback_ids)
    with get_conn() as conn:
        conn.execute(
            f"UPDATE feedback SET applied_in_episode_id=? WHERE id IN ({placeholders})",
            [episode_id] + feedback_ids,
        )


def list_topic_weights() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM topic_weights ORDER BY weight DESC, topic ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_weight_map() -> dict[str, float]:
    return {r["topic"]: float(r["weight"]) for r in list_topic_weights()}


def upsert_storyline(key: str, title: str, summary: str, episode_id: str) -> None:
    now = utc_now_iso()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT episode_ids_json FROM storylines WHERE storyline_key=?", (key,)
        ).fetchone()
        ep_ids: list[str] = json.loads(row["episode_ids_json"]) if row else []
        if episode_id not in ep_ids:
            ep_ids.append(episode_id)
        conn.execute(
            """
            INSERT INTO storylines(storyline_key, title, summary, episode_ids_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(storyline_key) DO UPDATE SET
              title=excluded.title,
              summary=excluded.summary,
              episode_ids_json=excluded.episode_ids_json,
              updated_at=excluded.updated_at
            """,
            (key, title, summary, json.dumps(ep_ids), now),
        )


def list_storylines() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM storylines ORDER BY updated_at DESC"
        ).fetchall()
    return [
        {
            "storyline_key": r["storyline_key"],
            "title": r["title"],
            "summary": r["summary"],
            "episode_ids": json.loads(r["episode_ids_json"] or "[]"),
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def log_run(
    run_id: str | None,
    episode_id: str | None,
    stage: str,
    message: str,
    level: str = "info",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO run_logs(run_id, episode_id, stage, level, message, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (run_id, episode_id, stage, level, message, utc_now_iso()),
        )


def list_run_logs(run_id: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if run_id:
            rows = conn.execute(
                "SELECT * FROM run_logs WHERE run_id=? ORDER BY id ASC LIMIT ?",
                (run_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM run_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
    return [dict(r) for r in rows]


def _row_to_user(r: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": r["id"],
        "workos_user_id": r["workos_user_id"],
        "email": r["email"],
        "name": r["name"],
        "auth_mode": r["auth_mode"],
        "feed_token": r["feed_token"],
        "playlist_slug": r["playlist_slug"],
        "youtube_playlist_id": r["youtube_playlist_id"],
        "youtube_playlist_url": r["youtube_playlist_url"],
        "selected_topics": json.loads(r["selected_topics_json"] or "[]"),
        "enabled_connectors": json.loads(r["enabled_connectors_json"] or "[]"),
        "onboarding_done": bool(r["onboarding_done"]),
        "created_at": r["created_at"],
    }


def upsert_user(
    *,
    email: str,
    name: str,
    workos_user_id: str | None = None,
    auth_mode: str = "demo",
) -> dict[str, Any]:
    norm_email = email.strip().lower()
    now = utc_now_iso()
    with get_conn() as conn:
        existing = None
        if workos_user_id:
            existing = conn.execute(
                "SELECT * FROM users WHERE workos_user_id=?", (workos_user_id,)
            ).fetchone()
        if not existing:
            existing = conn.execute(
                "SELECT * FROM users WHERE email=?", (norm_email,)
            ).fetchone()
        if existing:
            conn.execute(
                "UPDATE users SET name=?, auth_mode=?, workos_user_id=COALESCE(?, workos_user_id) WHERE id=?",
                (name.strip() or existing["name"], auth_mode, workos_user_id, existing["id"]),
            )
            row = conn.execute("SELECT * FROM users WHERE id=?", (existing["id"],)).fetchone()
            return _row_to_user(row)

        uid = new_id("usr")
        slug_base = "".join(ch if ch.isalnum() else "-" for ch in name.lower()).strip("-")[:18] or "listener"
        playlist_slug = f"{slug_base}-{uid[-4:]}"
        # Share the station's feed_token for the primary single-tenant Sprite feed
        station_tok = conn.execute(
            "SELECT value FROM settings WHERE key='feed_token'"
        ).fetchone()
        tok = station_tok[0] if station_tok else generate_feed_token()
        conn.execute(
            """
            INSERT INTO users(
              id, workos_user_id, email, name, auth_mode, feed_token,
              playlist_slug, selected_topics_json, onboarding_done, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, '[]', 0, ?)
            """,
            (uid, workos_user_id, norm_email, name.strip() or norm_email.split("@")[0], auth_mode, tok, playlist_slug, now),
        )
        row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        return _row_to_user(row)


def create_session(user_id: str) -> str:
    sid = f"sess_{generate_feed_token()}"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO sessions(session_id, user_id, created_at) VALUES (?, ?, ?)",
            (sid, user_id, utc_now_iso()),
        )
    return sid


def get_user_by_session(session_id: str | None) -> dict[str, Any] | None:
    if not session_id:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT u.* FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.session_id = ?
            """,
            (session_id,),
        ).fetchone()
    return _row_to_user(row) if row else None


def delete_session(session_id: str | None) -> None:
    if not session_id:
        return
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))


def update_user_preferences(
    user_id: str,
    *,
    selected_topics: list[str] | None = None,
    enabled_connectors: list[str] | None = None,
    onboarding_done: bool | None = None,
    youtube_playlist_id: str | None = None,
    youtube_playlist_url: str | None = None,
) -> dict[str, Any] | None:
    with get_conn() as conn:
        if selected_topics is not None:
            conn.execute(
                "UPDATE users SET selected_topics_json=? WHERE id=?",
                (json.dumps(selected_topics), user_id),
            )
        if enabled_connectors is not None:
            conn.execute(
                "UPDATE users SET enabled_connectors_json=? WHERE id=?",
                (json.dumps(enabled_connectors), user_id),
            )
        if onboarding_done is not None:
            conn.execute(
                "UPDATE users SET onboarding_done=? WHERE id=?",
                (1 if onboarding_done else 0, user_id),
            )
        if youtube_playlist_id is not None:
            conn.execute(
                "UPDATE users SET youtube_playlist_id=? WHERE id=?",
                (youtube_playlist_id, user_id),
            )
        if youtube_playlist_url is not None:
            conn.execute(
                "UPDATE users SET youtube_playlist_url=? WHERE id=?",
                (youtube_playlist_url, user_id),
            )
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return _row_to_user(row) if row else None


def get_user_by_playlist_slug(slug: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE playlist_slug=?", (slug,)).fetchone()
    return _row_to_user(row) if row else None


def replace_beats(beats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with get_conn() as conn:
        conn.execute("DELETE FROM beats")
        for b in beats:
            bid = b.get("id") or new_id("beat")
            conn.execute(
                """
                INSERT INTO beats(id, kind, name, config_json, priority, enabled)
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (bid, b["kind"], b["name"], json.dumps(b.get("config") or {}), float(b.get("priority", 1.0))),
            )
        rows = conn.execute("SELECT * FROM beats ORDER BY priority DESC, name ASC").fetchall()
    return [_row_to_beat(r) for r in rows]

