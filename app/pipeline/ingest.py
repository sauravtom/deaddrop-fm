"""Multi-source Beat ingestion with strict timeouts and graceful degradation."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from typing import Any

from app import db
from app.connectors import box, github
from app.connectors.base import ConnectorError, http_request

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", text or ""))).strip()


def _parse_rss_xml(xml_text: str, source_name: str, limit: int = 8) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    # RSS 2.0 <item>
    for el in root.findall(".//item")[:limit]:
        title = _strip_html(el.findtext("title") or "")
        link = (el.findtext("link") or "").strip()
        desc = _strip_html(el.findtext("description") or "")[:500]
        pub = (el.findtext("pubDate") or "").strip()
        if title:
            items.append(
                {
                    "source": "rss",
                    "source_name": source_name,
                    "title": title,
                    "summary": desc or f"Trending link from {source_name}.",
                    "url": link,
                    "published_at": pub,
                    "tags": _infer_tags(f"{title} {desc} {source_name}"),
                }
            )
    if items:
        return items

    # Atom <entry>
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for el in root.findall(".//a:entry", ns)[:limit]:
        title = _strip_html(el.findtext("a:title", default="", namespaces=ns))
        link_el = el.find("a:link", ns)
        link = link_el.attrib.get("href", "") if link_el is not None else ""
        desc = _strip_html(
            el.findtext("a:summary", default="", namespaces=ns)
            or el.findtext("a:content", default="", namespaces=ns)
        )[:500]
        pub = el.findtext("a:updated", default="", namespaces=ns)
        if title:
            items.append(
                {
                    "source": "rss",
                    "source_name": source_name,
                    "title": title,
                    "summary": desc or f"Atom update from {source_name}.",
                    "url": link,
                    "published_at": pub,
                    "tags": _infer_tags(f"{title} {desc} {source_name}"),
                }
            )
    return items


def _infer_tags(text: str) -> list[str]:
    low = text.lower()
    vocab = [
        ("sqlite", "sqlite"),
        ("wal", "wal"),
        ("firecracker", "firecracker"),
        ("sprite", "fly-sprites"),
        ("sandbox", "sandboxes"),
        ("deepgram", "voice-ai"),
        ("voice", "voice-ai"),
        ("podcast", "audio"),
        ("pinecone", "vector-db"),
        ("rag", "vector-db"),
        ("box", "storage"),
        ("css", "css-styling"),
        ("tailwind", "css-styling"),
        ("react", "frontend"),
        ("python", "python"),
        ("rust", "rust"),
        ("security", "security"),
        ("oauth", "security"),
        ("llm", "agents"),
        ("agent", "agents"),
    ]
    found: list[str] = []
    for needle, tag in vocab:
        if needle in low and tag not in found:
            found.append(tag)
    return found[:4] or ["tech-news"]


def _fetch_rss_beat(url: str, name: str, mock_mode: bool) -> list[dict[str, Any]]:
    if mock_mode:
        return _mock_rss_items()
    resp = http_request("GET", url, timeout=12)
    return _parse_rss_xml(resp.text(), source_name=name, limit=8)


def _mock_rss_items() -> list[dict[str, Any]]:
    return [
        {
            "source": "rss",
            "source_name": "Hacker News Frontpage",
            "title": "Why personal agents are moving from stateless lambdas to sleeping microVMs",
            "summary": (
                "Show HN and comments debate persistent ext4 disks, instant wake-on-HTTP, "
                "and why cron-scheduled sandboxes cut idle bills to pennies for solo builders."
            ),
            "url": "https://news.ycombinator.com/",
            "published_at": "2026-12-29T09:10:00Z",
            "tags": ["fly-sprites", "sandboxes", "agents"],
            "storyline_key": "sprites-2-evolution",
        },
        {
            "source": "rss",
            "source_name": "Hacker News Frontpage",
            "title": "Minor CSS utility v4.2.1 tweaks margin rounding helpers",
            "summary": (
                "A small stylesheet maintenance patch adjusts sub-pixel rounding across "
                "three responsive utility classes and updates docs screenshots."
            ),
            "url": "https://news.ycombinator.com/",
            "published_at": "2026-12-29T07:45:00Z",
            "tags": ["css-styling", "frontend"],
        },
        {
            "source": "rss",
            "source_name": "Hacker News Frontpage",
            "title": "Streaming low-latency voice turn-taking for interactive podcasts",
            "summary": (
                "Builders share latency numbers combining Nova-3 transcription and Aura-2 "
                "synthesis so listeners can interrupt pre-recorded shows mid-sentence."
            ),
            "url": "https://deepgram.com/",
            "published_at": "2026-12-29T05:30:00Z",
            "tags": ["voice-ai", "audio", "agents"],
            "storyline_key": "voice-interruptions",
        },
    ]


def collect_candidates(
    run_id: str | None = None,
    episode_id: str | None = None,
    mock_mode: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Poll every enabled Beat. Returns (candidates, warnings)."""
    beats = db.list_beats(enabled_only=True)
    candidates: list[dict[str, Any]] = []
    warnings: list[str] = []

    topic_keywords: list[tuple[str, str, float]] = []
    for beat in beats:
        kind = beat["kind"]
        cfg = beat["config"]
        if kind == "topic_query":
            for kw in cfg.get("keywords", []):
                topic_keywords.append((str(kw).lower(), beat["id"], float(beat["priority"])))
            db.mark_beat_polled(beat["id"], "active filter")
            continue

        try:
            items: list[dict[str, Any]] = []
            if kind == "github_repo":
                items = github.fetch_repo_updates(cfg.get("repos", []))
            elif kind == "github_starred":
                items = github.fetch_starred_updates(int(cfg.get("limit", 8)))
            elif kind == "rss":
                items = _fetch_rss_beat(cfg.get("url", ""), beat["name"], mock_mode=mock_mode)
            elif kind == "box_inbox":
                items = box.fetch_inbox_documents(limit=4)
            elif kind == "hackernews":
                from app.pipeline import horizon_sources

                items = horizon_sources.fetch_hn_with_comments(
                    limit=int(cfg.get("limit", 5)),
                    top_comments=int(cfg.get("top_comments", 3)),
                    min_score=int(cfg.get("min_score", 20)),
                    mock_mode=mock_mode,
                )
            elif kind == "bluesky":
                from app.pipeline import horizon_sources

                items = horizon_sources.fetch_bluesky(
                    handles=cfg.get("handles"),
                    keywords=cfg.get("keywords"),
                    limit=int(cfg.get("limit", 5)),
                    min_likes=int(cfg.get("min_likes", 0)),
                    mock_mode=mock_mode,
                )
            elif kind == "mastodon":
                from app.pipeline import horizon_sources

                items = horizon_sources.fetch_mastodon(
                    instance=cfg.get("instance", "mastodon.social"),
                    hashtag=cfg.get("hashtag"),
                    account=cfg.get("account"),
                    limit=int(cfg.get("limit", 5)),
                    mock_mode=mock_mode,
                )
            elif kind == "google_news":
                from app.pipeline import horizon_sources

                items = horizon_sources.fetch_google_news_rss(
                    query=cfg.get("query", "AI agents"),
                    limit=int(cfg.get("limit", 5)),
                    mock_mode=mock_mode,
                )
            elif kind == "gdelt":
                from app.pipeline import horizon_sources

                items = horizon_sources.fetch_gdelt(
                    query=cfg.get("query", "artificial intelligence"),
                    limit=int(cfg.get("limit", 4)),
                    mock_mode=mock_mode,
                )
            elif kind == "reddit":
                from app.pipeline import horizon_sources

                items = horizon_sources.fetch_reddit(
                    subreddit=cfg.get("subreddit", "LocalLLaMA"),
                    limit=int(cfg.get("limit", 4)),
                    top_comments=int(cfg.get("top_comments", 2)),
                    mock_mode=mock_mode,
                )

            for item in items:
                item["beat_id"] = beat["id"]
                item["beat_name"] = beat["name"]
                item["beat_priority"] = float(beat["priority"])
                if cfg.get("profile") and not item.get("profile"):
                    item["profile"] = cfg["profile"]
                candidates.append(item)

            msg = f"Fetched {len(items)} item(s) from {beat['name']}"
            db.mark_beat_polled(beat["id"], f"ok ({len(items)})")
            db.log_run(run_id, episode_id, "ingest", msg)
        except ConnectorError as exc:
            warn = f"Skipped {beat['name']}: {exc}"
            warnings.append(warn)
            db.mark_beat_polled(beat["id"], "skipped (error)")
            db.log_run(run_id, episode_id, "ingest", warn, level="warn")
        except Exception as exc:
            warn = f"Skipped {beat['name']}: {exc}"
            warnings.append(warn)
            db.mark_beat_polled(beat["id"], "skipped (error)")
            db.log_run(run_id, episode_id, "ingest", warn, level="warn")

    # Apply topic_query beat boosts onto matching collected candidates
    for item in candidates:
        hay = f"{item.get('title', '')} {item.get('summary', '')} {' '.join(item.get('tags', []))}".lower()
        for kw, beat_id, prio in topic_keywords:
            if kw and kw in hay:
                item["beat_priority"] = max(float(item.get("beat_priority", 1.0)), prio + 0.35)
                item.setdefault("tags", [])
                if kw not in item["tags"]:
                    item["tags"].append(kw)
                item.setdefault("matched_topic_beat", beat_id)

    return candidates, warnings
