"""End-to-end tests for DeadDrop FM (connectors, adaptive feedback, RSS, Range audio, Interrupt)."""

from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

# Isolate test DB and force offline mock mode before importing app modules
_TMP = tempfile.TemporaryDirectory()
os.environ["DEADDROP_DATA_DIR"] = _TMP.name
os.environ["DEADDROP_MOCK"] = "1"
os.environ["DEADDROP_PUBLIC_URL"] = "https://deaddrop.example.sprites.app"

import socket
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

import uvicorn

from app import config, db, feedback
from app.connectors.base import build_multipart_ordered
from app.main import app
from app.pipeline import produce
from app.seed_demo import seed_demo_if_empty


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _req(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    data: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    body = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


class TestDeadDropFM(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config.ensure_dirs()
        db.init_db()
        seed_demo_if_empty(base_url="https://deaddrop.example.sprites.app")
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cfg = uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="error")
        cls.server = uvicorn.Server(cfg)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        for _ in range(50):
            try:
                status, _, _ = _req("GET", f"{cls.base}/healthz")
                if status == 200:
                    break
            except Exception:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.should_exit = True
        cls.thread.join(timeout=3)

    def test_box_multipart_attributes_before_file(self) -> None:
        body, ctype = build_multipart_ordered(
            fields=[("attributes", '{"name":"ep.mp3","parent":{"id":"0"}}')],
            file_field=("file", "ep.mp3", b"FAKE_MP3_BYTES", "audio/mpeg"),
        )
        self.assertIn("multipart/form-data; boundary=", ctype)
        attr_pos = body.find(b'name="attributes"')
        file_pos = body.find(b'name="file"')
        self.assertGreater(attr_pos, -1)
        self.assertGreater(file_pos, attr_pos, "Box gateway requires attributes BEFORE file!")

    def test_feedback_rule_derivation(self) -> None:
        rules = feedback.derive_preference_rules(
            segment={"topic_tags": ["css-styling", "frontend"]},
            vote=-1,
            note_text="Skip minor CSS patches and go deeper on SQLite WAL internals.",
        )
        self.assertIn("css-styling", rules["mute"])
        self.assertIn("sqlite", rules["boost"])
        self.assertNotIn("sqlite", rules["mute"])

    def test_zero_secret_env_audit(self) -> None:
        audit = config.env_secret_audit()
        self.assertIn("raw_api_keys_in_env", audit)
        self.assertIsInstance(audit["raw_api_keys_in_env"], int)

    def test_adaptive_generation_applies_feedback_and_links_storyline(self) -> None:
        pending_before = db.list_feedback(pending_only=True)
        self.assertGreaterEqual(len(pending_before), 1, "Seed should provide pending feedback")

        res = produce.generate_episode(
            base_url="https://deaddrop.example.sprites.app",
            render_video=True,
            max_stories=3,
        )
        ep2 = res["episode"]
        self.assertEqual(ep2["status"], "ready")
        self.assertGreater(ep2["duration_sec"], 5.0)
        self.assertTrue(Path(ep2["audio_path"]).exists())
        self.assertTrue(Path(ep2["cover_path"]).exists())
        self.assertTrue(ep2["video_path"] and Path(ep2["video_path"]).exists())
        self.assertIn("Adapted", ep2["title"])
        self.assertTrue(ep2["adaptation_note"])

        # Confirm muted CSS story was deprioritized out of the top 3 adapted segments
        all_headlines = " ".join(s["headline"].lower() for s in ep2["segments"])
        self.assertNotIn("minor css", all_headlines)

        # Confirm feedback items were marked applied in ep2
        pending_after = db.list_feedback(pending_only=True)
        self.assertEqual(len(pending_after), 0)

        # Confirm multi-day storyline grew to 2 episodes
        storylines = {s["storyline_key"]: s for s in db.list_storylines()}
        self.assertIn("sprites-2-evolution", storylines)
        self.assertGreaterEqual(len(storylines["sprites-2-evolution"]["episode_ids"]), 2)

    def test_rss_feed_and_range_streaming_and_token_gate(self) -> None:
        token = db.get_feed_token()
        bad_status, _, _ = _req("GET", f"{self.base}/feed.xml?token=wrong")
        self.assertEqual(bad_status, 403)

        status, headers, body = _req("GET", f"{self.base}/feed.xml?token={token}")
        self.assertEqual(status, 200)
        self.assertIn("application/rss+xml", headers["content-type"])
        root = ET.fromstring(body.decode("utf-8"))
        items = root.findall(".//item")
        self.assertGreaterEqual(len(items), 1)
        desc = items[0].findtext("description") or ""
        self.assertIn("/f/", desc)
        self.assertIn("/feedback/", desc)

        ep_id = db.list_episodes()[0]["id"]
        # Verify Range 206 Partial Content for Apple Podcasts / Pocket Casts
        r_status, r_headers, r_body = _req(
            "GET",
            f"{self.base}/episodes/{ep_id}/audio.mp3?token={token}",
            headers={"Range": "bytes=0-1023"},
        )
        self.assertEqual(r_status, 206)
        self.assertEqual(len(r_body), 1024)
        self.assertEqual(r_headers.get("accept-ranges"), "bytes")

    def test_mobile_feedback_confirm_and_interrupt_host(self) -> None:
        import json

        token = db.get_feed_token()
        ep_id = db.list_episodes()[0]["id"]

        # GET landing page must NOT write feedback (bot-prefetch safe)
        count_before = len(db.list_feedback(pending_only=False))
        p_status, _, _ = _req("GET", f"{self.base}/f/{ep_id}/1?v=up&t={token}")
        self.assertEqual(p_status, 200)
        self.assertEqual(len(db.list_feedback(pending_only=False)), count_before)

        # POST confirm commits feedback
        c_status, _, _ = _req(
            "POST",
            f"{self.base}/f/{ep_id}/1/confirm",
            data={"token": token, "vote": "1", "note": "Love firecracker snapshots"},
        )
        self.assertEqual(c_status, 200)
        self.assertEqual(len(db.list_feedback(pending_only=False)), count_before + 1)

        # Live Interrupt Host (text fallback)
        i_status, _, i_body = _req(
            "POST",
            f"{self.base}/api/interrupt",
            data={
                "episode_id": ep_id,
                "timestamp_ms": "5000",
                "question_text": "Does this survive cold sleep?",
            },
        )
        self.assertEqual(i_status, 200)
        payload = json.loads(i_body.decode("utf-8"))
        self.assertTrue(payload["answer_text"])
        self.assertTrue(payload["audio_url"].startswith("/uploads/interrupt-"))

    def test_onboarding_workos_catalog_sample_and_playlist(self) -> None:
        import json

        # 1. Sample audio streams with Range 206 before any sign-in
        s_status, s_headers, s_body = _req(
            "GET",
            f"{self.base}/sample/audio.mp3",
            headers={"Range": "bytes=0-511"},
        )
        self.assertEqual(s_status, 206)
        self.assertEqual(len(s_body), 512)
        self.assertEqual(s_headers.get("accept-ranges"), "bytes")

        # 2. Apple News-style catalog returns >= 8 curated tiles
        c_status, _, c_body = _req("GET", f"{self.base}/api/catalog")
        self.assertEqual(c_status, 200)
        topics = json.loads(c_body.decode("utf-8"))["topics"]
        self.assertGreaterEqual(len(topics), 8)

        # 3. WorkOS start endpoint returns clean demo fallback when connector not attached
        ws_req = urllib.request.Request(
            f"{self.base}/api/auth/workos/start",
            data=json.dumps({"email": "rohan@example.com"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(ws_req, timeout=10) as resp:
            ws_data = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(ws_data["mode"], "demo")

        # 4. Demo AuthKit sign-in sets session cookie & creates user
        da_req = urllib.request.Request(
            f"{self.base}/api/auth/demo",
            data=json.dumps({"name": "Rohan", "email": "rohan@example.com"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(da_req, timeout=10) as resp:
            set_cookie = resp.headers.get("Set-Cookie", "")
            user_data = json.loads(resp.read().decode("utf-8"))["user"]
        self.assertIn("deaddrop_session=", set_cookie)
        cookie_kv = set_cookie.split(";", 1)[0]
        self.assertEqual(user_data["email"], "rohan@example.com")

        # 5. Onboarding completion replaces beats & returns RSS + Playlist URLs
        ob_req = urllib.request.Request(
            f"{self.base}/api/onboarding/complete",
            data=json.dumps(
                {
                    "selected_topics": ["ai-agents", "cloud-microvms"],
                    "custom_inputs": ["sqlite/sqlite"],
                    "enabled_connectors": ["workos", "github", "box", "pinecone", "deepgram", "llm", "youtube"],
                    "show_name": "Rohan Daily",
                    "target_minutes": "4",
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "Cookie": cookie_kv},
            method="POST",
        )
        with urllib.request.urlopen(ob_req, timeout=10) as resp:
            ob_data = json.loads(resp.read().decode("utf-8"))
        self.assertIn("/feed.xml?token=", ob_data["rss_url"])
        self.assertIn("/playlist/", ob_data["playlist_url"])
        self.assertGreaterEqual(ob_data["beats_count"], 3)

        # Wait briefly for async Episode 1 thread to finish or confirm playlist page renders
        pl_path = urllib.parse.urlparse(ob_data["playlist_url"]).path
        p_status, _, p_body = _req("GET", f"{self.base}{pl_path}")
        self.assertEqual(p_status, 200)
        self.assertIn("VIDEO PLAYLIST", p_body.decode("utf-8"))
        self.assertIn("Rohan Daily", p_body.decode("utf-8"))

    def test_horizon_sources_and_balanced_quotas(self) -> None:
        from app.pipeline import horizon_sources, profiles, scriptwriter

        # Retry-After delta-seconds parsing
        self.assertEqual(horizon_sources._parse_retry_after("15"), 15.0)
        self.assertIsNone(horizon_sources._parse_retry_after(None))

        # All 6 Horizon-inspired mock fetchers return rich structured items
        hn = horizon_sources.fetch_hn_with_comments(mock_mode=True)
        self.assertGreaterEqual(len(hn), 1)
        self.assertGreaterEqual(len(hn[0].get("comments", [])), 1)
        self.assertEqual(len(horizon_sources.fetch_bluesky(mock_mode=True)), 1)
        self.assertEqual(len(horizon_sources.fetch_mastodon(mock_mode=True)), 1)
        self.assertEqual(len(horizon_sources.fetch_google_news_rss("Fly.io", mock_mode=True)), 1)
        self.assertEqual(len(horizon_sources.fetch_gdelt("AI", mock_mode=True)), 1)
        self.assertGreaterEqual(len(horizon_sources.fetch_reddit("LocalLLaMA", mock_mode=True)), 1)

        # Balanced digest quotas cap a noisy single source so diverse beats get airtime
        noisy = [
            (2.0 - i * 0.05, {"title": f"HN {i}", "source": "hackernews", "profile": "tech-news", "tags": []})
            for i in range(4)
        ] + [
            (1.1, {"title": "Bsky Note", "source": "bluesky", "profile": "ai-creator", "tags": []}),
            (1.0, {"title": "SQLite Bench", "source": "github_release", "profile": "tech-blog", "tags": ["sqlite"]}),
        ]
        picked = profiles.apply_balanced_quotas(noisy, max_stories=4, per_source_cap=2)
        hn_count = sum(1 for p in picked if p["source"] == "hackernews")
        self.assertLessEqual(hn_count, 2)
        self.assertEqual(len(picked), 4)

        # Scriptwriter weaves HN community comment into Maya/Devon banter
        script = scriptwriter._deterministic_script(
            stories=[hn[0]],
            pending_feedback=[],
            settings=db.get_settings(),
            adaptation_note="",
        )
        all_lines = " ".join(
            t["text"] for seg in script["segments"] for t in seg.get("turns", [])
        )
        self.assertIn(hn[0]["comments"][0]["author"], all_lines)


if __name__ == "__main__":
    unittest.main()
