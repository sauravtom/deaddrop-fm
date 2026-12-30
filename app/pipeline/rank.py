"""Story ranking, Pinecone deduplication, storyline threading, and taste adaptation."""

from __future__ import annotations

from typing import Any

from app import db
from app.connectors import pinecone


def select_stories(
    candidates: list[dict[str, Any]],
    *,
    max_stories: int = 4,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Rank candidates using topic weights + pending feedback + storyline continuity.

    Returns (selected_stories, pending_feedback_list).
    """
    weight_map = db.get_weight_map()
    pending_fb = db.list_feedback(pending_only=True, limit=25)
    prior_storylines = {s["storyline_key"]: s for s in db.list_storylines()}

    # Build temporary boost/mute adjustments from pending feedback rules
    pending_boost: set[str] = set()
    pending_mute: set[str] = set()
    for fb in pending_fb:
        rules = fb.get("derived_rules") or {}
        pending_boost.update(t.lower() for t in rules.get("boost", []))
        pending_mute.update(t.lower() for t in rules.get("mute", []))

    scored: list[tuple[float, dict[str, Any]]] = []
    seen_titles: set[str] = set()

    for item in candidates:
        title_key = item.get("title", "").strip().lower()
        if not title_key or title_key in seen_titles:
            continue
        seen_titles.add(title_key)

        score = float(item.get("beat_priority", 1.0))
        tags = [t.lower() for t in item.get("tags", [])]
        hay = f"{title_key} {item.get('summary', '').lower()}"

        # Apply durable topic taste weights (from SQLite + Pinecone feedback loop)
        for tag in tags:
            score += weight_map.get(tag, 0.0) * 0.9
            if tag in pending_boost:
                score += 0.9
            if tag in pending_mute:
                score -= 1.4
        for topic, w in weight_map.items():
            if topic in hay and topic not in tags:
                score += w * 0.45

        # Storyline continuity bonus + reference linking
        sk = item.get("storyline_key")
        if sk and sk in prior_storylines:
            prev = prior_storylines[sk]
            item["storyline_ref"] = {
                "storyline_key": sk,
                "title": prev["title"],
                "summary": prev["summary"],
                "last_episode_id": prev["episode_ids"][-1] if prev["episode_ids"] else None,
            }
            score += 0.45
        else:
            # Query Pinecone for prior aired segment similarity when live gateway is active
            matches = pinecone.query_similar("segments", f"{item.get('title')} {item.get('summary')}", top_k=2)
            if matches:
                top = matches[0]
                sim = float(top.get("score") or 0.0)
                meta = top.get("metadata") or {}
                if sim > 0.91:
                    # Near-duplicate without new storyline hook
                    score -= 1.6
                elif sim > 0.72 and meta.get("episode_id"):
                    item["storyline_ref"] = {
                        "storyline_key": meta.get("storyline_key") or "follow-up",
                        "title": meta.get("headline") or "Previous story",
                        "summary": meta.get("text") or "",
                        "last_episode_id": meta.get("episode_id"),
                    }
                    score += 0.3

        # Drop strongly muted stories unless we have fewer than 2 options
        item["_score"] = round(score, 3)
        scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    # Pick top stories while encouraging beat diversity
    selected: list[dict[str, Any]] = []
    beat_counts: dict[str, int] = {}
    for score, item in scored:
        if len(selected) >= max_stories:
            break
        if score < -0.25 and len(selected) >= 2:
            continue
        bid = item.get("beat_id") or item.get("source") or "misc"
        if beat_counts.get(bid, 0) >= 2 and len(scored) > max_stories:
            continue
        beat_counts[bid] = beat_counts.get(bid, 0) + 1
        selected.append(item)

    if not selected and scored:
        selected = [scored[0][1]]

    return selected, pending_fb
