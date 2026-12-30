"""Podcast 2.0 + iTunes RSS 2.0 feed generator with embedded 1-tap feedback links."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote


def _rfc2822(iso_str: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    except ValueError:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return format_datetime(dt)


def _fmt_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def build_shownotes_html(episode: dict[str, Any], base_url: str, token: str) -> str:
    ep_id = episode["id"]
    tok = quote(token, safe="")
    parts: list[str] = []

    if episode.get("adaptation_note"):
        parts.append(
            f"<p><strong>🔄 Adapted from your feedback:</strong> "
            f"{html.escape(episode['adaptation_note'])}</p>"
        )

    parts.append(f"<p>{html.escape(episode.get('summary_md', '').replace('**', ''))}</p>")
    parts.append("<h3>Segments &amp; 1-Tap Feedback</h3><ol>")
    for seg in episode.get("segments", []):
        seq = seg["seq"]
        ts = _fmt_duration(seg.get("start_ms", 0) / 1000.0)
        hl = html.escape(seg.get("headline", f"Segment {seq + 1}"))
        up_url = f"{base_url}/f/{ep_id}/{seq}?v=up&t={tok}"
        down_url = f"{base_url}/f/{ep_id}/{seq}?v=down&t={tok}"
        src_html = ""
        if seg.get("source_urls"):
            src_link = html.escape(seg["source_urls"][0])
            src_html = f' · <a href="{src_link}">Source</a>'
        parts.append(
            f"<li><strong>[{ts}] {hl}</strong> — "
            f'<a href="{up_url}">🔥 More like this</a> · '
            f'<a href="{down_url}">⏭ Less of this</a>{src_html}</li>'
        )
    parts.append("</ol>")
    voice_url = f"{base_url}/feedback/{ep_id}?t={tok}"
    parts.append(
        f'<p><a href="{voice_url}"><strong>🎙 Leave a voice or text note for tomorrow\'s hosts</strong></a> '
        f'· <a href="{base_url}/?ep={quote(ep_id, safe="")}">Open in DeadDrop Studio (Interrupt Host live)</a></p>'
    )
    return "\n".join(parts)


def build_shownotes_markdown(episode: dict[str, Any], base_url: str, token: str) -> str:
    ep_id = episode["id"]
    lines = [f"# {episode['title']}", ""]
    if episode.get("adaptation_note"):
        lines += [f"> **Adapted from your feedback:** {episode['adaptation_note']}", ""]
    lines += [episode.get("summary_md", ""), "", "## Chapters & Feedback"]
    for seg in episode.get("segments", []):
        seq = seg["seq"]
        ts = _fmt_duration(seg.get("start_ms", 0) / 1000.0)
        lines.append(
            f"- [{ts}] **{seg['headline']}** — "
            f"[More]({base_url}/f/{ep_id}/{seq}?v=up&t={token}) | "
            f"[Less]({base_url}/f/{ep_id}/{seq}?v=down&t={token})"
        )
    lines += ["", f"Voice feedback: {base_url}/feedback/{ep_id}?t={token}", ""]
    return "\n".join(lines)


def build_rss_xml(
    episodes: list[dict[str, Any]],
    settings: dict[str, str],
    base_url: str,
    token: str,
) -> str:
    tok = quote(token, safe="")
    show_name = html.escape(settings.get("show_name", "DeadDrop FM"))
    tagline = html.escape(settings.get("show_tagline", "Personal morning intelligence."))
    author = html.escape(settings.get("show_author", "Maya & Devon · DeadDrop FM"))
    cover_url = f"{base_url}/assets/cover_base.jpg"
    self_url = f"{base_url}/feed.xml?token={tok}"

    items_xml: list[str] = []
    for ep in episodes:
        if ep.get("status") != "ready":
            continue
        ep_id = ep["id"]
        audio_url = f"{base_url}/episodes/{ep_id}/audio.mp3?token={tok}"
        chapters_url = f"{base_url}/episodes/{ep_id}/chapters.json?token={tok}"
        transcript_url = f"{base_url}/episodes/{ep_id}/transcript.json?token={tok}"
        ep_cover = f"{base_url}/episodes/{ep_id}/cover.png?token={tok}" if ep.get("cover_path") else cover_url
        audio_path = Path(ep["audio_path"]) if ep.get("audio_path") else None
        byte_len = audio_path.stat().st_size if (audio_path and audio_path.exists()) else 0
        notes_html = build_shownotes_html(ep, base_url, token)

        items_xml.append(
            f"""    <item>
      <title>{html.escape(ep['title'])}</title>
      <guid isPermaLink="false">deaddrop-fm:{html.escape(ep_id)}</guid>
      <pubDate>{_rfc2822(ep['created_at'])}</pubDate>
      <link>{base_url}/?ep={quote(ep_id, safe='')}</link>
      <description><![CDATA[{notes_html}]]></description>
      <enclosure url="{html.escape(audio_url)}" length="{byte_len}" type="audio/mpeg" />
      <itunes:duration>{_fmt_duration(ep.get('duration_sec', 0))}</itunes:duration>
      <itunes:image href="{html.escape(ep_cover)}" />
      <itunes:explicit>false</itunes:explicit>
      <podcast:chapters url="{html.escape(chapters_url)}" type="application/json+chapters" />
      <podcast:transcript url="{html.escape(transcript_url)}" type="application/json" />
    </item>"""
        )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
     xmlns:podcast="https://podcastindex.org/namespace/1.0"
     xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>{show_name}</title>
    <link>{html.escape(base_url)}</link>
    <atom:link href="{html.escape(self_url)}" rel="self" type="application/rss+xml" />
    <description>{tagline}</description>
    <language>en-us</language>
    <itunes:author>{author}</itunes:author>
    <itunes:summary>{tagline}</itunes:summary>
    <itunes:explicit>false</itunes:explicit>
    <itunes:category text="Technology" />
    <itunes:image href="{html.escape(cover_url)}" />
    <image>
      <url>{html.escape(cover_url)}</url>
      <title>{show_name}</title>
      <link>{html.escape(base_url)}</link>
    </image>
{chr(10).join(items_xml)}
  </channel>
</rss>
"""
