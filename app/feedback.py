"""Listener feedback rule extraction, voice-note ingestion, and live Interrupt Host call-in."""

from __future__ import annotations

import re
import uuid
from typing import Any

from app import db
from app.config import UPLOADS_DIR
from app.connectors import deepgram, llm, pinecone
from app.connectors.base import ConnectorError

_MUTE_RE = re.compile(
    r"(?:skip|stop|less(?: of)?|mute|drop|bored of|avoid|no more)\s+([a-z0-9][a-z0-9\-\s]{1,28})",
    re.IGNORECASE,
)
_BOOST_RE = re.compile(
    r"(?:more(?: of| on)?|deeper(?: on| into)?|love|keep|focus on|boost|cover)\s+([a-z0-9][a-z0-9\-\s]{1,28})",
    re.IGNORECASE,
)
_STOP_WORDS = {"the", "this", "that", "about", "it", "and", "please", "on", "to", "for", "a", "an", "in"}


def _clean_phrase(raw: str) -> str:
    cleaned = re.split(r"[,.;!?]|(?:\band\b)|(?:\bbut\b)", raw.strip())[0]
    tokens = [t.lower() for t in cleaned.split() if t.lower() not in _STOP_WORDS]
    return "-".join(tokens[:2]) if tokens else ""


def derive_preference_rules(
    segment: dict[str, Any] | None,
    vote: int | None,
    note_text: str | None,
) -> dict[str, list[str]]:
    boost: list[str] = []
    mute: list[str] = []

    if segment:
        tags = [t.lower() for t in (segment.get("topic_tags") or []) if t not in ("station-intro", "outro")]
        if vote == 1:
            boost.extend(tags[:3])
        elif vote == -1:
            mute.extend(tags[:3])

    if note_text:
        clauses = re.split(r"[,.;!?]+|\band\b|\bbut\b|\binstead of\b", note_text, flags=re.IGNORECASE)
        vocab = (
            ("sqlite", "sqlite"),
            ("wal", "wal"),
            ("css", "css-styling"),
            ("tailwind", "css-styling"),
            ("firecracker", "firecracker"),
            ("sprite", "fly-sprites"),
            ("security", "security"),
            ("voice", "voice-ai"),
            ("deepgram", "voice-ai"),
        )
        for clause in clauses:
            c = clause.strip()
            if not c:
                continue
            low = c.lower()
            is_boost = any(w in low for w in ("more", "deeper", "love", "focus", "keep", "boost"))
            is_mute = any(w in low for w in ("stop", "skip", "less", "bored", "drop", "no more", "avoid", "mute"))
            for m in _BOOST_RE.finditer(c):
                tok = _clean_phrase(m.group(1))
                if tok and tok not in boost:
                    boost.append(tok)
            for m in _MUTE_RE.finditer(c):
                tok = _clean_phrase(m.group(1))
                if tok and tok not in mute:
                    mute.append(tok)
            for kw, norm in vocab:
                if kw in low:
                    if is_mute and not is_boost and norm not in mute:
                        mute.append(norm)
                    elif is_boost and not is_mute and norm not in boost:
                        boost.append(norm)

    # Ensure a topic isn't simultaneously boosted and muted (explicit boost wins)
    mute = [m for m in mute if m not in boost]
    return {"boost": boost[:5], "mute": mute[:5]}


def record_feedback(
    episode_id: str,
    segment_id: str | None,
    source: str,
    vote: int | None,
    note_text: str | None,
) -> dict[str, Any]:
    ep = db.get_episode(episode_id)
    if not ep:
        raise ValueError(f"Episode '{episode_id}' not found.")
    segment = None
    if segment_id:
        for s in ep.get("segments", []):
            if s["id"] == segment_id:
                segment = s
                break

    rules = derive_preference_rules(segment, vote, note_text)
    fb = db.add_feedback(
        episode_id=episode_id,
        segment_id=segment_id,
        source=source,
        vote=vote,
        note_text=(note_text or "").strip() or None,
        derived_rules=rules,
    )

    # Upsert preference vector into Pinecone (when gateway connector is active)
    summary_txt = f"vote={vote} source={source} boost={rules['boost']} mute={rules['mute']} note={note_text or ''}"
    pinecone.upsert_record(
        "preferences",
        fb["id"],
        summary_txt,
        {
            "episode_id": episode_id,
            "vote": vote or 0,
            "boost": rules["boost"],
            "mute": rules["mute"],
        },
    )
    return fb


def record_voice_feedback(
    episode_id: str,
    segment_id: str | None,
    audio_bytes: bytes,
    content_type: str = "audio/webm",
) -> dict[str, Any]:
    transcript, stt_engine = deepgram.transcribe_audio(audio_bytes, content_type=content_type)
    fb = record_feedback(
        episode_id=episode_id,
        segment_id=segment_id,
        source="voice_note",
        vote=None,
        note_text=transcript,
    )
    return {"feedback": fb, "transcript": transcript, "stt_engine": stt_engine}


def handle_interrupt(
    episode_id: str,
    timestamp_ms: int,
    audio_bytes: bytes | None,
    question_text: str | None,
    content_type: str = "audio/webm",
) -> dict[str, Any]:
    """Answer a live mid-episode caller question in character using active segment + Pinecone memory."""
    ep = db.get_episode(episode_id)
    if not ep:
        raise ValueError(f"Episode '{episode_id}' not found.")

    settings = db.get_settings()
    host_b = settings.get("host_b_name", "Devon")
    voice_b = settings.get("host_b_voice", "aura-2-apollo-en")

    stt_engine = "text-input"
    q_text = (question_text or "").strip()
    if audio_bytes and not q_text:
        q_text, stt_engine = deepgram.transcribe_audio(audio_bytes, content_type=content_type)
    if not q_text:
        q_text = "Can you explain the practical tradeoff of this segment in one line?"

    # Locate the exact segment playing at timestamp_ms
    active_seg = None
    for seg in ep.get("segments", []):
        if seg["start_ms"] <= timestamp_ms <= seg["end_ms"]:
            active_seg = seg
            break
    if not active_seg and ep.get("segments"):
        active_seg = ep["segments"][min(1, len(ep["segments"]) - 1)]

    seg_context = ""
    if active_seg:
        seg_context = f"Segment: {active_seg['headline']}\n" + "\n".join(
            f"{t['speaker']}: {t['text']}" for t in active_seg.get("transcript", [])
        )

    recalled = pinecone.query_similar("segments", q_text, top_k=2)
    memory_txt = "\n".join(
        f"- ({m.get('metadata', {}).get('episode_id', 'past')}): {m.get('metadata', {}).get('text', '')}"
        for m in recalled
    )

    answer_text = ""
    llm_engine = "offline-host-reply"
    try:
        sys_p = (
            f"You are {host_b}, the dry, helpful systems-engineer co-host on {settings.get('show_name', 'DeadDrop FM')}. "
            "A listener just hit 'Interrupt Host' mid-episode. Answer in 2 crisp spoken sentences (under 55 words), "
            "in character, referencing the active segment only. No markdown or URLs."
        )
        usr_p = (
            f"Active Segment Context:\n{seg_context[:1000]}\n\n"
            f"Past Episode Memory:\n{memory_txt or 'None'}\n\n"
            f"Caller Question: {q_text}"
        )
        answer_text, llm_engine = llm.complete_text(sys_p, usr_p, max_tokens=160, temperature=0.5)
        answer_text = answer_text.strip()
    except ConnectorError:
        pass

    if not answer_text:
        hl = active_seg["headline"] if active_seg else "this segment"
        answer_text = (
            f"Good caller question! Right here during {hl}, the short answer is yes—your persistent "
            "ext4 disk and SQLite state survive snapshots and cold wakes intact, and because secrets "
            "stay in the Sprites connector gateway, a forked reader can't leak anything. "
            "I've flagged your follow-up so we'll dig deeper tomorrow—back to the show!"
        )

    reply_mp3, tts_engine = deepgram.synthesize_speech(
        answer_text, model=voice_b, speaker_slot="b"
    )
    reply_id = f"interrupt-{uuid.uuid4().hex[:8]}.mp3"
    reply_path = UPLOADS_DIR / reply_id
    reply_path.write_bytes(reply_mp3)

    # Also log the caller question as a positive curiosity signal for future episodes!
    fb = record_feedback(
        episode_id=episode_id,
        segment_id=active_seg["id"] if active_seg else None,
        source="interrupt",
        vote=1,
        note_text=f"Caller asked: {q_text}",
    )

    return {
        "question": q_text,
        "speaker": host_b,
        "answer_text": answer_text,
        "audio_url": f"/uploads/{reply_id}",
        "segment_headline": active_seg["headline"] if active_seg else None,
        "feedback_id": fb["id"],
        "engines": {"stt": stt_engine, "llm": llm_engine, "tts": tts_engine},
    }
