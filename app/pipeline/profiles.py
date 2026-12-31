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
        quota_cap=6,
    ),
    "tech-blog": EditorialProfile(
        id="tech-blog",
        label="Engineering Deep Dive",
        guidance="Frame the engineering problem, unpack the solution/benchmarks, and end with one transferable takeaway.",
        quota_cap=3,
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
        quota_cap=2,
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


def _is_english_item(item: dict[str, Any]) -> bool:
    if item.get("lang") and str(item["lang"]).lower().startswith("en"):
        return True
    txt = str(item.get("title") or "")
    alpha = [ch for ch in txt if ch.isalpha()]
    if len(alpha) < 6:
        return True
    latin = sum(1 for ch in alpha if "a" <= ch.lower() <= "z")
    return (latin / len(alpha)) >= 0.78


def apply_balanced_quotas(
    scored_items: list[tuple[float, dict[str, Any]]],
    *,
    max_stories: int = 8,
    per_source_cap: int = 3,
) -> list[dict[str, Any]]:
    """Two-pass selection: enforce diversity first, then fill up to max_stories cleanly."""
    # Prefer English items for English podcast hosts when available
    english_pool = [(s, it) for s, it in scored_items if _is_english_item(it)]
    pool = english_pool if english_pool else scored_items

    distinct_sources = {(it.get("source") or it.get("beat_id") or "misc") for _, it in pool}
    effective_src_cap = max_stories if len(distinct_sources) <= 1 else per_source_cap

    selected: list[dict[str, Any]] = []
    selected_ids: set[int] = set()
    source_counts: dict[str, int] = {}
    profile_counts: dict[str, int] = {}

    # Pass 1: respect diversity quotas across active sources/profiles
    for idx, (score, item) in enumerate(pool):
        if len(selected) >= max_stories:
            break
        if score < -0.25 and len(selected) >= 2:
            continue
        prof = resolve_profile(item)
        item["profile"] = prof.id
        item["profile_guidance"] = prof.guidance

        src_key = item.get("source") or item.get("beat_id") or "misc"
        if source_counts.get(src_key, 0) >= effective_src_cap and len(distinct_sources) > 1:
            continue
        if profile_counts.get(prof.id, 0) >= prof.quota_cap and len(distinct_sources) > 1:
            continue

        source_counts[src_key] = source_counts.get(src_key, 0) + 1
        profile_counts[prof.id] = profile_counts.get(prof.id, 0) + 1
        selected.append(item)
        selected_ids.add(idx)

    # Pass 2: fill remaining slots up to max_stories so episodes hit 5-10 min length
    if len(selected) < max_stories:
        for idx, (score, item) in enumerate(pool):
            if len(selected) >= max_stories:
                break
            if idx in selected_ids or (score < -0.25 and len(selected) >= 2):
                continue
            prof = resolve_profile(item)
            item["profile"] = prof.id
            item["profile_guidance"] = prof.guidance
            selected.append(item)
            selected_ids.add(idx)

    if not selected and scored_items:
        top_item = scored_items[0][1]
        prof = resolve_profile(top_item)
        top_item["profile"] = prof.id
        top_item["profile_guidance"] = prof.guidance
        selected = [top_item]

    return selected
