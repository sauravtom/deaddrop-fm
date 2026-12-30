"""Audio synthesis, procedural broadcast cues, ffmpeg mastering, and dynamic cover art."""

from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import tempfile
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.config import ASSETS_DIR
from app.connectors import deepgram


def _write_cue_wav(path: Path, kind: str) -> None:
    """Synthesize warm, royalty-free analog radio intro, bumper, or outro cues."""
    sr = 44100
    if kind == "intro":
        duration = 2.1
        chords = [(0.0, 220.0), (0.35, 277.18), (0.7, 329.63), (1.05, 440.0)]
    elif kind == "bumper":
        duration = 0.65
        chords = [(0.0, 329.63), (0.2, 440.0)]
    else:  # outro
        duration = 1.6
        chords = [(0.0, 440.0), (0.3, 329.63), (0.6, 220.0)]

    n = int(sr * duration)
    buf = bytearray()
    for i in range(n):
        t = i / sr
        val = 0.0
        for start, freq in chords:
            dt = t - start
            if dt >= 0:
                env = math.exp(-dt * 2.8) * min(1.0, dt / 0.02)
                val += env * (0.65 * math.sin(2 * math.pi * freq * dt) + 0.25 * math.sin(4 * math.pi * freq * dt))
        # Soft fade out at end
        val *= min(1.0, (duration - t) / 0.15)
        pcm = int(max(-1.0, min(1.0, val * 0.22)) * 32767)
        buf.extend(struct.pack("<h", pcm))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def _cue_to_mp3(kind: str, out_path: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / f"{kind}.wav"
        _write_cue_wav(wav_path, kind)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                "-acodec", "libmp3lame", "-ab", "128k", "-ar", "44100", "-ac", "1",
                str(out_path),
            ],
            check=True,
            timeout=20,
        )


def probe_duration_ms(audio_path: Path) -> int:
    if not shutil.which("ffprobe"):
        return 3000
    proc = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    try:
        return int(round(float(proc.stdout.strip()) * 1000))
    except ValueError:
        return 2500


def render_episode_cover(episode_id: str, title: str, show_name: str, out_path: Path) -> Path:
    """Create a 1400x1400 iTunes-compliant PNG cover using generated studio artwork."""
    base_file = ASSETS_DIR / "cover_base.jpg"
    if base_file.exists():
        img = Image.open(base_file).convert("RGBA").resize((1400, 1400), Image.Resampling.LANCZOS)
    else:
        img = Image.new("RGBA", (1400, 1400), (24, 21, 18, 255))

    overlay = Image.new("RGBA", (1400, 1400), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Subtle lower vignette for crisp editorial typography
    for y in range(960, 1400):
        alpha = int(175 * ((y - 960) / 440))
        draw.line([(0, y), (1400, y)], fill=(18, 15, 12, alpha))

    font_title = _load_font(56)
    font_sub = _load_font(30)
    font_badge = _load_font(24)

    draw.text((88, 72), "DEADDROP FM  ·  PERSONAL RADIO", fill=(224, 159, 78, 235), font=font_badge)

    # Wrap title safely within 1224px max line width (1400 - 2*88)
    max_w = 1224
    words = title.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if draw.textlength(cand, font=font_title) <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:2]

    y_title = 1140 if len(lines) == 2 else 1196
    draw.text((88, y_title - 48), show_name.upper(), fill=(224, 159, 78, 240), font=font_sub)
    for ln in lines:
        draw.text((88, y_title), ln, fill=(241, 233, 220, 255), font=font_title)
        y_title += 66
    draw.text((88, 1296), f"EPISODE  {episode_id.upper()}", fill=(196, 182, 162, 215), font=font_badge)

    composed = Image.alpha_composite(img, overlay).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    composed.save(str(out_path), format="PNG", optimize=True)
    return out_path


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def synthesize_episode_audio(
    episode_dir: Path,
    script: dict[str, Any],
    settings: dict[str, str],
) -> tuple[Path, list[dict[str, Any]], float, str]:
    """Synthesize all dialogue turns, mix with radio cues, and master episode.mp3.

    Returns (mp3_path, enriched_segments_with_timestamps, duration_sec, tts_engine).
    """
    episode_dir.mkdir(parents=True, exist_ok=True)
    voice_a = settings.get("host_a_voice", "aura-2-thalia-en")
    voice_b = settings.get("host_b_voice", "aura-2-apollo-en")
    name_a = settings.get("host_a_name", "Maya")
    name_b = settings.get("host_b_name", "Devon")

    segments_in = script.get("segments") or []

    # Prepare flat task list for bounded-concurrency TTS calls
    tasks: list[tuple[int, int, str, str]] = []
    for s_idx, seg in enumerate(segments_in):
        for t_idx, turn in enumerate(seg.get("turns") or []):
            slot = "b" if turn.get("speaker") == "b" else "a"
            tasks.append((s_idx, t_idx, slot, turn.get("text", "").strip()))

    engines_seen: set[str] = set()
    turn_audio: dict[tuple[int, int], bytes] = {}

    def _run_tts(item: tuple[int, int, str, str]) -> tuple[tuple[int, int], bytes, str]:
        s_i, t_i, slot, text = item
        model = voice_b if slot == "b" else voice_a
        audio_bytes, eng = deepgram.synthesize_speech(text, model=model, speaker_slot=slot)
        return (s_i, t_i), audio_bytes, eng

    with ThreadPoolExecutor(max_workers=3) as pool:
        for key, raw, eng in pool.map(_run_tts, tasks):
            turn_audio[key] = raw
            engines_seen.add(eng)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        intro_mp3 = tmp_dir / "cue_intro.mp3"
        bumper_mp3 = tmp_dir / "cue_bumper.mp3"
        outro_mp3 = tmp_dir / "cue_outro.mp3"
        _cue_to_mp3("intro", intro_mp3)
        _cue_to_mp3("bumper", bumper_mp3)
        _cue_to_mp3("outro", outro_mp3)

        concat_files: list[Path] = [intro_mp3]
        cursor_ms = probe_duration_ms(intro_mp3)

        enriched_segments: list[dict[str, Any]] = []
        for s_idx, seg in enumerate(segments_in):
            if s_idx > 0:
                concat_files.append(bumper_mp3)
                cursor_ms += probe_duration_ms(bumper_mp3)
            seg_start = cursor_ms
            turns_out: list[dict[str, Any]] = []
            for t_idx, turn in enumerate(seg.get("turns") or []):
                slot = "b" if turn.get("speaker") == "b" else "a"
                p = tmp_dir / f"s{s_idx}_t{t_idx}.mp3"
                p.write_bytes(turn_audio[(s_idx, t_idx)])
                dur = probe_duration_ms(p)
                turns_out.append(
                    {
                        "speaker": name_b if slot == "b" else name_a,
                        "slot": slot,
                        "text": turn.get("text", "").strip(),
                        "start_ms": cursor_ms,
                        "end_ms": cursor_ms + dur,
                    }
                )
                concat_files.append(p)
                cursor_ms += dur

            enriched_segments.append(
                {
                    "seq": s_idx,
                    "beat_id": seg.get("beat_id"),
                    "headline": seg.get("headline", f"Segment {s_idx + 1}"),
                    "topic_tags": list(seg.get("topic_tags") or []),
                    "source_urls": list(seg.get("source_urls") or []),
                    "storyline_key": seg.get("storyline_key") or None,
                    "start_ms": seg_start,
                    "end_ms": cursor_ms,
                    "transcript": turns_out,
                }
            )

        concat_files.append(outro_mp3)
        list_file = tmp_dir / "concat.txt"
        list_file.write_text(
            "\n".join(f"file '{p}'" for p in concat_files) + "\n", encoding="utf-8"
        )

        final_mp3 = episode_dir / "episode.mp3"
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-acodec", "libmp3lame", "-ab", "128k", "-ar", "44100", "-ac", "1",
                "-metadata", f"title={script.get('title', 'DeadDrop FM')}",
                "-metadata", f"artist={settings.get('show_author', 'Maya & Devon')}",
                "-metadata", f"album={settings.get('show_name', 'DeadDrop FM')}",
                str(final_mp3),
            ],
            check=True,
            timeout=90,
        )

    duration_sec = round(probe_duration_ms(final_mp3) / 1000.0, 2)
    (episode_dir / "chapters.json").write_text(
        json.dumps(
            {
                "version": "1.2.0",
                "chapters": [
                    {
                        "startTime": round(s["start_ms"] / 1000.0, 2),
                        "title": s["headline"],
                        "url": s["source_urls"][0] if s["source_urls"] else None,
                    }
                    for s in enriched_segments
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (episode_dir / "transcript.json").write_text(
        json.dumps(
            {
                "episode_title": script.get("title"),
                "segments": enriched_segments,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    tts_label = ", ".join(sorted(engines_seen)) or "offline-demo-synth"
    return final_mp3, enriched_segments, duration_sec, tts_label
