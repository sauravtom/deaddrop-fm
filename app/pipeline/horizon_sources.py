"""Zero-key multi-source news scrapers inspired by Thysrael/Horizon (MIT License).

Patterns adapted from Horizon v2.1:
  - Hacker News Firebase API with top community comments (gives hosts real debate).
  - Bluesky public AppView host split: public.api.bsky.app for author feeds,
    api.bsky.app for unauthenticated searchPosts.
  - Mastodon public hashtag / account feeds preserving remote user@instance handles.
  - Google News RSS keyword search (safe stdlib XML parsing — immune to feedparser path bug).
  - GDELT global breaking news DOC API.
  - Reddit listing fetcher with /login redirect detection and top comments.
  - HTTP 429 Retry-After handling (honors delta-seconds or HTTP-date up to 60s, else skips).
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from typing import Any

from app.connectors.base import ConnectorError, HttpResponse

_TAG_RE = re.compile(r"<[^>]+>")
_NOISE_BLOCK_RE = re.compile(r"<(script|style|noscript|nav|footer|header|svg)[^>]*>.*?</\1>", re.I | re.S)
_P_RE = re.compile(r"<p[^>]*>(.*?)</p>", re.I | re.S)
_USER_AGENT = "DeadDropFM/0.2 (+https://github.com/sauravtom/deaddrop-fm; Horizon-inspired)"


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", text or ""))).strip()


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    raw = value.strip()
    try:
        secs = float(raw)
        return max(0.0, secs)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def fetch_with_retry_after(url: str, *, timeout: float = 12.0, accept: str | None = None) -> HttpResponse:
    """GET with strict timeout and single Retry-After retry (max 60s) on HTTP 429."""
    headers = {"User-Agent": _USER_AGENT}
    if accept:
        headers["Accept"] = accept
    for attempt in range(2):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                final_url = resp.geturl() or url
                if "/login" in final_url.lower() and "/login" not in url.lower():
                    raise ConnectorError(f"Redirected to login page for {url}")
                return HttpResponse(
                    status=resp.status,
                    body=resp.read(),
                    headers={k.lower(): v for k, v in resp.headers.items()},
                )
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 0:
                delay = _parse_retry_after(exc.headers.get("Retry-After"))
                if delay is not None and delay <= 60.0:
                    time.sleep(min(delay, 12.0))
                    continue
                raise ConnectorError(f"Rate limited (HTTP 429) on {url}; skipped retry.") from exc
            err_body = exc.read() if exc.fp else b""
            raise ConnectorError(
                f"GET {url} -> HTTP {exc.code}: {err_body[:200].decode('utf-8', errors='replace')}"
            ) from exc
        except ConnectorError:
            raise
        except Exception as exc:
            raise ConnectorError(f"GET {url} failed: {exc}") from exc
    raise ConnectorError(f"GET {url} exhausted retries")


def _infer_tags(text: str, extra: list[str] | None = None) -> list[str]:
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
        ("cve", "security"),
        ("llm", "agents"),
        ("agent", "agents"),
        ("mcp", "agents"),
        ("bluesky", "social-web"),
        ("mastodon", "social-web"),
        ("kernel", "systems"),
        ("startup", "startups"),
        ("funding", "finance"),
    ]
    found: list[str] = list(extra or [])
    for needle, tag in vocab:
        if needle in low and tag not in found:
            found.append(tag)
    return found[:5] or ["tech-news"]


def _is_mostly_english(text: str) -> bool:
    """Keep English-language stories for English podcast hosts unless none exist."""
    alpha = [ch for ch in (text or "") if ch.isalpha()]
    if len(alpha) < 8:
        return True
    latin = sum(1 for ch in alpha if "a" <= ch.lower() <= "z")
    return (latin / len(alpha)) >= 0.78


_BOILERPLATE_RE = re.compile(
    r"(accept cookies|privacy policy|all rights reserved|sign up for our newsletter|"
    r"subscribe to read|enable javascript|terms of service|skip to content)",
    re.I,
)


def extract_article_excerpt(url: str, max_chars: int = 1800) -> str:
    """Lightweight stdlib HTML readability excerpt fallback when RSS lacks body text."""
    if not url or not url.startswith(("http://", "https://")):
        return ""
    if any(skip in url.lower() for skip in ("youtube.com", "x.com", "twitter.com")):
        return ""
    try:
        resp = fetch_with_retry_after(url, timeout=8.0, accept="text/html")
        ctype = resp.headers.get("content-type", "")
        if "html" not in ctype.lower():
            return ""
        cleaned = _NOISE_BLOCK_RE.sub(" ", resp.text()[:180_000])
        paras = []
        for match in _P_RE.finditer(cleaned):
            txt = _strip_html(match.group(1))
            if len(txt) >= 65 and not _BOILERPLATE_RE.search(txt):
                paras.append(txt)
            if sum(len(p) for p in paras) >= max_chars:
                break
        return " ".join(paras)[:max_chars]
    except Exception:
        return ""


def fetch_hn_with_comments(
    limit: int = 10,
    top_comments: int = 3,
    min_score: int = 25,
    mock_mode: bool = False,
) -> list[dict[str, Any]]:
    """Fetch Hacker News top stories plus top N comments and article excerpts via Firebase API."""
    if mock_mode:
        return _mock_hn_items()[:limit]

    base = "https://hacker-news.firebaseio.com/v0"
    ids = fetch_with_retry_after(f"{base}/topstories.json", timeout=10.0).json()
    if not isinstance(ids, list):
        raise ConnectorError("HN returned invalid topstories payload")

    def _load_story(sid: int) -> dict[str, Any] | None:
        try:
            item = fetch_with_retry_after(f"{base}/item/{sid}.json", timeout=8.0).json()
            if not isinstance(item, dict) or item.get("type") != "story" or item.get("dead") or item.get("deleted"):
                return None
            score = int(item.get("score") or 0)
            if score < min_score:
                return None
            title = (item.get("title") or "").strip()
            if not title or not _is_mostly_english(title):
                return None
            url = item.get("url") or f"https://news.ycombinator.com/item?id={sid}"
            domain = urllib.parse.urlparse(url).netloc.removeprefix("www.")
            descendants = int(item.get("descendants") or 0)
            summary = _strip_html(item.get("text") or "")
            comments: list[dict[str, Any]] = []
            for kid in (item.get("kids") or [])[: top_comments * 3]:
                if len(comments) >= top_comments:
                    break
                try:
                    c = fetch_with_retry_after(f"{base}/item/{kid}.json", timeout=6.0).json()
                    if isinstance(c, dict) and not c.get("deleted") and not c.get("dead"):
                        c_txt = _strip_html(c.get("text") or "")[:450]
                        if c_txt and len(c_txt) >= 35 and _is_mostly_english(c_txt):
                            comments.append(
                                {"author": c.get("by") or "anon", "text": c_txt, "source_type": "hackernews"}
                            )
                except Exception:
                    continue
            if not summary and url.startswith("http") and "news.ycombinator.com" not in url:
                summary = extract_article_excerpt(url, max_chars=1800)
            if not summary:
                summary = f"Trending on Hacker News with {score} points and {descendants} comments."
            return {
                "source": "hackernews",
                "source_name": "Hacker News",
                "title": title,
                "summary": summary[:1800],
                "comments": comments,
                "score": score,
                "descendants": descendants,
                "domain": domain,
                "url": url,
                "discussion_url": f"https://news.ycombinator.com/item?id={sid}",
                "published_at": str(item.get("time") or ""),
                "tags": _infer_tags(f"{title} {summary}", extra=["hackernews"]),
                "profile": "tech-news",
                "lang": "en",
            }
        except Exception:
            return None

    out: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for res in pool.map(_load_story, ids[: min(limit * 3, 40)]):
            if res:
                out.append(res)
            if len(out) >= limit:
                break
    return out


def fetch_bluesky(
    handles: list[str] | None = None,
    keywords: list[str] | None = None,
    limit: int = 6,
    min_likes: int = 0,
    mock_mode: bool = False,
) -> list[dict[str, Any]]:
    """Fetch public Bluesky author feeds & keyword searches without authentication.

    Per Horizon: author feeds hit public.api.bsky.app while keyword search hits
    api.bsky.app (public.api.bsky.app rejects unauthenticated searchPosts).
    """
    if mock_mode:
        return _mock_bluesky_items()[:limit]

    items: list[dict[str, Any]] = []
    seen_uris: set[str] = set()

    for raw_h in (handles or [])[:5]:
        handle = raw_h.strip().lstrip("@")
        if not handle:
            continue
        q = urllib.parse.urlencode({"actor": handle, "filter": "posts_no_replies", "limit": min(limit, 25)})
        try:
            data = fetch_with_retry_after(
                f"https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?{q}",
                timeout=10.0,
            ).json()
            for entry in data.get("feed") or []:
                post = entry.get("post") or {}
                _append_bsky_post(items, seen_uris, post, min_likes=min_likes)
        except ConnectorError:
            continue

    for kw in (keywords or [])[:4]:
        q_str = kw.strip()
        if not q_str:
            continue
        q = urllib.parse.urlencode({"q": q_str, "sort": "top", "limit": min(limit, 20)})
        try:
            data = fetch_with_retry_after(
                f"https://api.bsky.app/xrpc/app.bsky.feed.searchPosts?{q}",
                timeout=10.0,
            ).json()
            for post in data.get("posts") or []:
                _append_bsky_post(items, seen_uris, post, min_likes=min_likes)
        except ConnectorError:
            continue

    return items[:limit]


def _append_bsky_post(
    items: list[dict[str, Any]],
    seen: set[str],
    post: dict[str, Any],
    *,
    min_likes: int,
) -> None:
    uri = post.get("uri") or ""
    if not uri or uri in seen:
        return
    likes = int(post.get("likeCount") or 0)
    if likes < min_likes:
        return
    record = post.get("record") or {}
    langs = record.get("langs") or []
    if langs and not any(str(l).lower().startswith("en") for l in langs):
        return
    text = (record.get("text") or "").strip()
    if len(text) < 25 or not _is_mostly_english(text):
        return
    seen.add(uri)
    author = (post.get("author") or {}).get("handle") or "bsky"
    rkey = uri.rsplit("/", 1)[-1]
    title = text.split("\n", 1)[0][:92]
    items.append(
        {
            "source": "bluesky",
            "source_name": f"Bluesky @{author}",
            "title": title,
            "summary": text[:600],
            "url": f"https://bsky.app/profile/{author}/post/{rkey}",
            "published_at": record.get("createdAt") or "",
            "score": likes,
            "tags": _infer_tags(text, extra=["bluesky"]),
            "profile": "ai-creator",
            "lang": "en",
        }
    )


def fetch_mastodon(
    instance: str = "mastodon.social",
    hashtag: str | None = None,
    account: str | None = None,
    limit: int = 6,
    mock_mode: bool = False,
) -> list[dict[str, Any]]:
    """Fetch public Mastodon hashtag or account timelines (zero auth)."""
    if mock_mode:
        return _mock_mastodon_items()[:limit]

    host = instance.strip().replace("https://", "").replace("http://", "").strip("/") or "mastodon.social"
    statuses: list[dict[str, Any]] = []
    if hashtag:
        tag = urllib.parse.quote(hashtag.strip().lstrip("#"), safe="")
        data = fetch_with_retry_after(
            f"https://{host}/api/v1/timelines/tag/{tag}?limit={min(limit, 20)}",
            timeout=10.0,
        ).json()
        if isinstance(data, list):
            statuses = data
    elif account:
        acct = urllib.parse.quote(account.strip().lstrip("@"), safe="@.")
        prof = fetch_with_retry_after(
            f"https://{host}/api/v1/accounts/lookup?acct={acct}",
            timeout=10.0,
        ).json()
        aid = prof.get("id")
        if aid:
            data = fetch_with_retry_after(
                f"https://{host}/api/v1/accounts/{aid}/statuses?exclude_replies=true&limit={min(limit, 20)}",
                timeout=10.0,
            ).json()
            if isinstance(data, list):
                statuses = data

    out: list[dict[str, Any]] = []
    for st in statuses[: limit * 2]:
        lang = str(st.get("language") or "").lower()
        if lang and not lang.startswith("en"):
            continue
        content = _strip_html(st.get("content") or "")
        cw = (st.get("spoiler_text") or "").strip()
        card = st.get("card") or {}
        if card.get("title"):
            content = f"{content} — Link: {card['title']} ({card.get('description', '')[:160]})".strip()
        if cw:
            content = f"[{cw}] {content}".strip()
        if len(content) < 20 or not _is_mostly_english(content):
            continue
        acct = (st.get("account") or {}).get("acct") or host
        out.append(
            {
                "source": "mastodon",
                "source_name": f"Mastodon @{acct}",
                "title": content[:92],
                "summary": content[:600],
                "url": st.get("url") or st.get("uri") or f"https://{host}",
                "published_at": st.get("created_at") or "",
                "score": int(st.get("favourites_count") or 0) + int(st.get("reblogs_count") or 0),
                "tags": _infer_tags(content, extra=["mastodon"]),
                "profile": "tech-news",
                "lang": "en",
            }
        )
        if len(out) >= limit:
            break
    return out


def fetch_google_news_rss(
    query: str,
    limit: int = 6,
    lang: str = "en-US",
    country: str = "US",
    mock_mode: bool = False,
) -> list[dict[str, Any]]:
    """Turn any keyword into live Google News RSS items (safe ET XML parsing)."""
    if mock_mode:
        return _mock_google_news_items(query)[:limit]

    q = urllib.parse.urlencode({"q": query, "hl": lang, "gl": country, "ceid": f"{country}:en"})
    resp = fetch_with_retry_after(f"https://news.google.com/rss/search?{q}", timeout=12.0)
    try:
        root = ET.fromstring(resp.text())
    except ET.ParseError:
        return []
    out: list[dict[str, Any]] = []
    for el in root.findall(".//item")[:limit]:
        title = _strip_html(el.findtext("title") or "")
        link = (el.findtext("link") or "").strip()
        source_el = el.find("source")
        pub_name = source_el.text.strip() if (source_el is not None and source_el.text) else "Google News"
        desc = _strip_html(el.findtext("description") or "")[:450]
        if title:
            out.append(
                {
                    "source": "google_news",
                    "source_name": pub_name,
                    "title": title,
                    "summary": desc or f"Reported by {pub_name}.",
                    "url": link,
                    "published_at": (el.findtext("pubDate") or "").strip(),
                    "tags": _infer_tags(f"{title} {desc} {query}", extra=["google-news"]),
                    "profile": "tech-news",
                }
            )
    return out


def fetch_gdelt(query: str, limit: int = 5, mock_mode: bool = False) -> list[dict[str, Any]]:
    """Fetch global breaking news matching a search query from GDELT DOC 2.0 API."""
    if mock_mode:
        return _mock_gdelt_items(query)[:limit]

    q = urllib.parse.urlencode(
        {"query": query, "mode": "artlist", "maxrecords": min(limit, 15), "format": "json", "sort": "datedesc"}
    )
    data = fetch_with_retry_after(f"https://api.gdeltproject.org/api/v2/doc/doc?{q}", timeout=12.0).json()
    out: list[dict[str, Any]] = []
    for art in (data.get("articles") or [])[:limit]:
        title = (art.get("title") or "").strip()
        if not title:
            continue
        domain = art.get("domain") or "GDELT"
        out.append(
            {
                "source": "gdelt",
                "source_name": domain,
                "title": title,
                "summary": f"Global coverage via {domain} ({art.get('language', 'en')}).",
                "url": art.get("url") or "",
                "published_at": art.get("seendate") or "",
                "tags": _infer_tags(f"{title} {query}", extra=["world-news"]),
                "profile": "tech-news",
            }
        )
    return out


def fetch_reddit(
    subreddit: str,
    limit: int = 5,
    top_comments: int = 2,
    mock_mode: bool = False,
) -> list[dict[str, Any]]:
    """Fetch subreddit hot posts with /login redirect guard and top non-mod comments."""
    if mock_mode:
        return _mock_reddit_items(subreddit)[:limit]

    sub = urllib.parse.quote(subreddit.strip().lstrip("r/"), safe="")
    data = fetch_with_retry_after(
        f"https://www.reddit.com/r/{sub}/hot.json?limit={min(limit * 2, 15)}",
        timeout=12.0,
    ).json()
    children = ((data.get("data") or {}).get("children")) or []
    out: list[dict[str, Any]] = []
    for ch in children:
        d = ch.get("data") or {}
        if d.get("stickied"):
            continue
        title = (d.get("title") or "").strip()
        if not title:
            continue
        selftext = (d.get("selftext") or "").strip()[:700]
        permalink = d.get("permalink") or ""
        comments: list[dict[str, Any]] = []
        if permalink and top_comments > 0:
            try:
                cdata = fetch_with_retry_after(
                    f"https://www.reddit.com{permalink}.json?limit={top_comments + 4}&sort=top",
                    timeout=8.0,
                ).json()
                if isinstance(cdata, list) and len(cdata) > 1:
                    for c_ch in ((cdata[1].get("data") or {}).get("children")) or []:
                        cd = c_ch.get("data") or {}
                        if cd.get("distinguished") == "moderator":
                            continue
                        body = (cd.get("body") or "").strip()[:320]
                        if body:
                            comments.append(
                                {"author": cd.get("author") or "redditor", "text": body, "source_type": "reddit"}
                            )
                        if len(comments) >= top_comments:
                            break
            except Exception:
                pass
        out.append(
            {
                "source": "reddit",
                "source_name": f"r/{subreddit.lstrip('r/')}",
                "title": title,
                "summary": selftext or f"Discussed in r/{subreddit.lstrip('r/')} ({d.get('score', 0)} upvotes).",
                "comments": comments,
                "score": int(d.get("score") or 0),
                "url": d.get("url") or f"https://www.reddit.com{permalink}",
                "tags": _infer_tags(f"{title} {selftext} {subreddit}", extra=["reddit"]),
                "profile": "tech-news",
            }
        )
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Offline Demo Fixtures (mirror real Horizon enriched structures w/ comments)
# ---------------------------------------------------------------------------

def _mock_hn_items() -> list[dict[str, Any]]:
    return [
        {
            "source": "hackernews",
            "source_name": "Hacker News",
            "title": "Show HN: Zero-key agent sandboxes using gateway-injected OAuth",
            "summary": (
                "Engineers share real production numbers after moving personal AI agents off .env files "
                "onto Firecracker microVMs where every third-party token stays in the control plane."
            ),
            "comments": [
                {
                    "author": "pg_fan",
                    "text": "Biggest win isn't even prompt-injection defense—it's rotating one OAuth token in one place instead of 14 sleeping VMs.",
                    "source_type": "hackernews",
                },
                {
                    "author": "skeptic_ops",
                    "text": "Watch out for connector path allowlists that block multipart uploads unless you match the upload subdomain path.",
                    "source_type": "hackernews",
                },
            ],
            "score": 412,
            "url": "https://news.ycombinator.com/",
            "tags": ["fly-sprites", "security", "agents", "hackernews"],
            "storyline_key": "zero-secret-agents",
            "profile": "tech-news",
        },
        {
            "source": "hackernews",
            "source_name": "Hacker News",
            "title": "SQLite WAL checkpoints at 100k writes/sec on persistent cloud ext4",
            "summary": (
                "Deep engineering post profiling wal_autocheckpoint, mmap_size, and synchronous=NORMAL "
                "for single-user AI agents living on durable microVM disks."
            ),
            "comments": [
                {
                    "author": "db_nerd",
                    "text": "People reach for Postgres reflexively when a single-tenant agent with WAL mode stays under 0.4ms p99.",
                    "source_type": "hackernews",
                },
            ],
            "score": 287,
            "url": "https://sqlite.org/wal.html",
            "tags": ["sqlite", "wal", "local-first", "hackernews"],
            "storyline_key": "sqlite-wal-ops",
            "profile": "tech-blog",
        },
    ]


def _mock_bluesky_items() -> list[dict[str, Any]]:
    return [
        {
            "source": "bluesky",
            "source_name": "Bluesky @simonwillison.net",
            "title": "Personal agents feel completely different once they wake on a schedule",
            "summary": (
                "Instead of another chat box waiting for prompts, a daily sleeping-VM agent that "
                "remembers yesterday's episode and adapts to your thumbs-down feels like real software."
            ),
            "url": "https://bsky.app/",
            "score": 164,
            "tags": ["agents", "bluesky", "social-web"],
            "profile": "ai-creator",
        }
    ]


def _mock_mastodon_items() -> list[dict[str, Any]]:
    return [
        {
            "source": "mastodon",
            "source_name": "Mastodon @infra@fosstodon.org",
            "title": "Why Podcast 2.0 JSON chapters + HTTP 206 Range streaming matter",
            "summary": (
                "Quick reminder for indie podcasters: Apple Podcasts and Pocket Casts silently reject "
                "feeds whose MP3 endpoints ignore Range requests."
            ),
            "url": "https://fosstodon.org/",
            "score": 52,
            "tags": ["audio", "mastodon", "social-web"],
            "profile": "tech-blog",
        }
    ]


def _mock_google_news_items(query: str) -> list[dict[str, Any]]:
    return [
        {
            "source": "google_news",
            "source_name": "Google News",
            "title": f"Latest developments in {query}: builders adopt personal audio briefings",
            "summary": f"Roundup tracking new releases, ecosystem announcements, and developer commentary around {query}.",
            "url": "https://news.google.com/",
            "tags": _infer_tags(query, extra=["google-news"]),
            "profile": "tech-news",
        }
    ]


def _mock_gdelt_items(query: str) -> list[dict[str, Any]]:
    return [
        {
            "source": "gdelt",
            "source_name": "GDELT Global Radar",
            "title": f"Global tech radar: shifting infrastructure patterns around {query}",
            "summary": f"Cross-outlet monitoring surfaced fresh international coverage mentioning {query}.",
            "url": "https://www.gdeltproject.org/",
            "tags": _infer_tags(query, extra=["world-news"]),
            "profile": "tech-news",
        }
    ]


def _mock_reddit_items(subreddit: str) -> list[dict[str, Any]]:
    return [
        {
            "source": "reddit",
            "source_name": f"r/{subreddit.lstrip('r/')}",
            "title": f"Top thread in r/{subreddit.lstrip('r/')}: voice AI latency tips for solo devs",
            "summary": "Community thread comparing streaming TTS cold starts and turn-taking cues for interactive apps.",
            "comments": [
                {
                    "author": "audio_builder",
                    "text": "Pre-generating a short transition chime hides STT + LLM latency completely.",
                    "source_type": "reddit",
                }
            ],
            "score": 195,
            "url": f"https://www.reddit.com/r/{subreddit.lstrip('r/')}",
            "tags": ["voice-ai", "audio", "reddit"],
            "profile": "tech-blog",
        }
    ]
