"""Editorial Processing Profiles & balanced digest quotas (inspired by Thysrael/Horizon v2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class EditorialProfile:
    id: str
    label: str
    guidance: str
    quota_cap: int = 2


PROFILES: dict[str, EditorialProfile] = {
    "tech-news": EditorialProfile(
        id="tech-news",
        label="Tech News",
        guidance="Lead with the concrete event, explain why it matters, and weave in top community comments or pushback.",
        quota_cap=2,
    ),
    "tech-blog": EditorialProfile(
        id="tech-blog",
        label="Engineering Deep Dive",
        guidance="Frame the engineering problem, unpack the solution/benchmarks, and end with one transferable takeaway.",
        quota_cap=2,
    ),
    "finance-news": EditorialProfile(
        id="finance-news",
        label="Markets & Startups",
        guidance="Summarize the business or funding signal cleanly and highlight the practical impact for builders.",
        quota_cap=2,
    ),
    "science-news": EditorialProfile(
        id="science-news",
        label="Science & Research",
        guidance="Highlight the finding, distinguish hype from evidence, and mention key limits or open questions.",
        quota_cap=1,
    ),
    "ai-creator": EditorialProfile(
        id="ai-creator",
        label="Builder Signal",
        guidance="Pull out the sharpest contrarian insight or trend from social discussion with zero fluff.",
        quota_cap=2,
    ),
}


def resolve_profile(item: dict[str, Any]) -> EditorialProfile:
    explicit = (item.get("profile") or "").strip().lower()
    if explicit in PROFILES:
        return PROFILES[explicit]
    src = (item.get("source") or "").lower()
    tags = {t.lower() for t in item.get("tags", [])}
    if src in ("bluesky", "mastodon"):
        return PROFILES["ai-creator"]
    if "finance" in tags or "startups" in tags:
        return PROFILES["finance-news"]
    if "science" in tags or "research" in tags:
        return PROFILES["science-news"]
    if src == "github_release" or "wal" in tags or "sqlite" in tags:
        return PROFILES["tech-blog"]
    return PROFILES["tech-news"]


def apply_balanced_quotas(
    scored_items: list[tuple[float, dict[str, Any]]],
    *,
    max_stories: int = 4,
    per_source_cap: int = 2,
) -> list[dict[str, Any]]:
    """Select highest-scoring items while preventing one source or profile from dominating."""
    selected: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}
    profile_counts: dict[str, int] = {}

    for score, item in scored_items:
        if len(selected) >= max_stories:
            break
        if score < -0.25 and len(selected) >= 2:
            continue
        prof = resolve_profile(item)
        item["profile"] = prof.id
        item["profile_guidance"] = prof.guidance

        src_key = item.get("source") or item.get("beat_id") or "misc"
        if source_counts.get(src_key, 0) >= per_source_cap and len(scored_items) > max_stories:
            continue
        if profile_counts.get(prof.id, 0) >= prof.quota_cap and len(scored_items) > max_stories:
            continue

        source_counts[src_key] = source_counts.get(src_key, 0) + 1
        profile_counts[prof.id] = profile_counts.get(prof.id, 0) + 1
        selected.append(item)

    if not selected and scored_items:
        # Guarantee at least one item if quotas were tight
        top_item = scored_items[0][1]
        prof = resolve_profile(top_item)
        top_item["profile"] = prof.id
        top_item["profile_guidance"] = prof.guidance
        selected = [top_item]

    return selected
