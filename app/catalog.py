"""Apple News-style curated topic catalog mapping clean tiles to real Beats."""

from __future__ import annotations

from typing import Any

# Each topic tile has a bold newsroom editorial swatch color, short subtitle,
# and concrete Beat definitions created automatically during onboarding.
TOPIC_CATALOG: list[dict[str, Any]] = [
    {
        "id": "hacker-news-daily",
        "title": "Hacker News Daily",
        "subtitle": "Top front-page stories & comments · Default",
        "swatch": "#ff6600",
        "accent": "#fff4ec",
        "tags": ["hackernews", "tech-news"],
        "default": True,
        "beats": [
            {"kind": "hackernews", "name": "Hacker News Front Page", "config": {"limit": 12, "top_comments": 3, "min_score": 25, "profile": "tech-news"}, "priority": 1.35},
        ],
    },
    {
        "id": "ai-agents",
        "title": "AI & Agents",
        "subtitle": "Models, sandboxes & agent tooling",
        "swatch": "#c93b4b",
        "accent": "#fff0f2",
        "tags": ["agents", "llm", "ai"],
        "beats": [
            {"kind": "bluesky", "name": "Bluesky AI Builders", "config": {"handles": ["simonwillison.net", "bsky.app"], "keywords": ["AI agents"], "limit": 4, "profile": "ai-creator"}, "priority": 1.15},
            {"kind": "topic_query", "name": "AI & Agents", "config": {"keywords": ["agent", "llm", "sandbox", "mcp"]}, "priority": 1.2},
        ],
    },
    {
        "id": "cloud-microvms",
        "title": "Cloud & MicroVMs",
        "subtitle": "Fly.io, Sprites, Firecracker & infra",
        "swatch": "#1f5e7a",
        "accent": "#eef6fa",
        "tags": ["fly-sprites", "firecracker", "infra"],
        "beats": [
            {"kind": "github_repo", "name": "Fly.io & Firecracker", "config": {"repos": ["superfly/sprites-docs", "firecracker-microvm/firecracker"], "profile": "tech-blog"}, "priority": 1.3},
            {"kind": "google_news", "name": "Google News: MicroVMs", "config": {"query": "Fly.io OR Firecracker microVM", "limit": 3, "profile": "tech-news"}, "priority": 1.05},
        ],
    },
    {
        "id": "github-oss",
        "title": "Open Source",
        "subtitle": "Releases from your GitHub stars",
        "swatch": "#24292f",
        "accent": "#f2f4f6",
        "tags": ["github", "open-source"],
        "beats": [
            {"kind": "github_starred", "name": "GitHub Starred Releases", "config": {"limit": 8, "profile": "tech-blog"}, "priority": 1.15},
        ],
    },
    {
        "id": "databases-sqlite",
        "title": "SQLite & Data",
        "subtitle": "Local-first, WAL & vector memory",
        "swatch": "#2e6b54",
        "accent": "#edf6f2",
        "tags": ["sqlite", "wal", "database"],
        "beats": [
            {"kind": "topic_query", "name": "SQLite & Local-First", "config": {"keywords": ["sqlite", "wal", "postgres", "litestream", "pinecone"]}, "priority": 1.2},
            {"kind": "mastodon", "name": "Mastodon #sqlite", "config": {"instance": "mastodon.social", "hashtag": "sqlite", "limit": 3, "profile": "tech-blog"}, "priority": 1.0},
        ],
    },
    {
        "id": "security-privacy",
        "title": "Security",
        "subtitle": "Zero-trust, auth & supply chain",
        "swatch": "#8a3c2f",
        "accent": "#faf0ed",
        "tags": ["security", "oauth", "auth"],
        "beats": [
            {"kind": "gdelt", "name": "GDELT Cybersecurity Radar", "config": {"query": "cybersecurity vulnerability oauth", "limit": 4, "profile": "tech-news"}, "priority": 1.1},
        ],
    },
    {
        "id": "voice-audio",
        "title": "Voice & Audio",
        "subtitle": "Speech models, TTS & podcast tech",
        "swatch": "#b85d19",
        "accent": "#fdf3ea",
        "tags": ["voice-ai", "audio"],
        "beats": [
            {"kind": "topic_query", "name": "Voice & Audio AI", "config": {"keywords": ["deepgram", "voice", "audio", "speech", "podcast"]}, "priority": 1.15},
            {"kind": "reddit", "name": "r/LocalLLaMA Voice Threads", "config": {"subreddit": "LocalLLaMA", "limit": 3, "top_comments": 2, "profile": "tech-blog"}, "priority": 1.0},
        ],
    },
    {
        "id": "systems-rust",
        "title": "Systems & Rust",
        "subtitle": "Performance, kernels & compilers",
        "swatch": "#6f4a2e",
        "accent": "#f8f2ec",
        "tags": ["rust", "systems"],
        "beats": [
            {"kind": "mastodon", "name": "Mastodon #rustlang", "config": {"instance": "mastodon.social", "hashtag": "rustlang", "limit": 4, "profile": "tech-blog"}, "priority": 1.05},
        ],
    },
    {
        "id": "dev-tools",
        "title": "Developer Tools",
        "subtitle": "CLIs, Python, uv & workflows",
        "swatch": "#384b82",
        "accent": "#eff2fa",
        "tags": ["python", "tooling"],
        "beats": [
            {"kind": "github_repo", "name": "Dev Tools Watch", "config": {"repos": ["astral-sh/uv", "astral-sh/ruff"]}, "priority": 1.05},
        ],
    },
    {
        "id": "startups-business",
        "title": "Startups & Markets",
        "subtitle": "Launches, essays & indie revenue",
        "swatch": "#2b4257",
        "accent": "#edf2f7",
        "tags": ["startups", "business"],
        "beats": [
            {"kind": "rss", "name": "Hacker News Top", "config": {"url": "https://hnrss.org/frontpage?count=10"}, "priority": 1.0},
        ],
    },
    {
        "id": "design-product",
        "title": "Design & Craft",
        "subtitle": "UI patterns, typography & UX",
        "swatch": "#9c3e67",
        "accent": "#faf0f5",
        "tags": ["design", "frontend"],
        "beats": [
            {"kind": "topic_query", "name": "Product & Design", "config": {"keywords": ["design", "typography", "interface", "ux"]}, "priority": 0.95},
        ],
    },
    {
        "id": "hardware-chips",
        "title": "Hardware & Chips",
        "subtitle": "Silicon, edge devices & robotics",
        "swatch": "#444c54",
        "accent": "#f1f3f5",
        "tags": ["hardware", "silicon"],
        "beats": [
            {"kind": "rss", "name": "Hardware & Robotics", "config": {"url": "https://hnrss.org/newest?q=hardware+OR+gpu+OR+robot&points=40"}, "priority": 0.95},
        ],
    },
    {
        "id": "box-reading-list",
        "title": "My Box Reading List",
        "subtitle": "PDFs & notes in /DeadDrop/Inbox",
        "swatch": "#0b5fc7",
        "accent": "#edf4fd",
        "tags": ["box-inbox", "notes"],
        "beats": [
            {"kind": "box_inbox", "name": "Box Reading List", "config": {"folder_name": "/DeadDrop/Inbox"}, "priority": 1.15},
        ],
    },
]

TOPIC_BY_ID: dict[str, dict[str, Any]] = {t["id"]: t for t in TOPIC_CATALOG}
