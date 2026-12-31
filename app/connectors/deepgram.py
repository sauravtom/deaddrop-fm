"""Deepgram Sprites Connector client — Aura-2 TTS co-hosts & Nova-3 STT voice input."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import tempfile
import urllib.parse
import wave
from pathlib import Path
from typing import Any

from app.connectors.base import ConnectorError, get_connector, http_request


def _edge_voice_for_slot(speaker_slot: str) -> str:
    return "en-US-AndrewNeural" if speaker_slot == "b" else "en-US-AvaNeural"


def _synthesize_edge_tts_mp3(text: str, speaker_slot: str = "a") -> bytes:
    """Zero-key neural speech synthesis via Microsoft Edge TTS for crisp spoken audio."""
    import asyncio
    import edge_tts

    voice = _edge_voice_for_slot(speaker_slot)
    clean_text = " ".join((text or "").split())
    if not clean_text:
        clean_text = "."

    async def _run() -> bytes:
        comm = edge_tts.Communicate(clean_text, voice=voice, rate="+4%")
        chunks: list[bytes] = []
        async for msg in comm.stream():
            if msg.get("type") == "audio":
                chunks.append(msg["data"])
        return b"".join(chunks)

    audio_bytes = asyncio.run(_run())
    if not audio_bytes:
        raise RuntimeError("edge-tts returned empty audio stream")
    return audio_bytes


def synthesize_speech(
    text: str,
    model: str = "aura-2-thalia-en",
    speaker_slot: str = "a",
) -> tuple[bytes, str]:
    """Return (mp3_bytes, engine_label). Priority: Deepgram Aura-2 -> edge-tts neural -> offline cadence."""
    info = get_connector("deepgram")
    if info.mode == "gateway" and info.gateway_base_url:
        q = urllib.parse.urlencode({"model": model, "encoding": "mp3"})
        resp = http_request(
            "POST",
            f"{info.gateway_base_url}/v1/speak?{q}",
            json_body={"text": text},
            timeout=35,
        )
        return resp.body, f"deepgram:{model}"

    if info.mode != "mock":
        voice = _edge_voice_for_slot(speaker_slot)
        for _attempt in range(2):
            try:
                return _synthesize_edge_tts_mp3(text, speaker_slot=speaker_slot), f"edge-tts:{voice}"
            except Exception:
                continue

    # Offline mock mode (unit tests or no outbound network): analog syllable-paced cue
    return _synthesize_demo_cadence_mp3(text, speaker_slot=speaker_slot), "offline-demo-synth"


def transcribe_audio(audio_bytes: bytes, content_type: str = "audio/webm") -> tuple[str, str]:
    """Return (transcript_text, engine_label). Uses Deepgram Nova-3 via Sprites connector when live."""
    info = get_connector("deepgram")
    if info.mode == "gateway" and info.gateway_base_url:
        q = urllib.parse.urlencode({"model": "nova-3", "smart_format": "true"})
        resp = http_request(
            "POST",
            f"{info.gateway_base_url}/v1/listen?{q}",
            headers={"Content-Type": content_type},
            raw_body=audio_bytes,
            timeout=30,
        )
        payload = resp.json() or {}
        alts = (
            payload.get("results", {})
            .get("channels", [{}])[0]
            .get("alternatives", [{}])
        )
        transcript = (alts[0].get("transcript") or "").strip()
        return transcript, "deepgram:nova-3"

    # Offline demo mode cannot run real cloud STT without Deepgram connector.
    return (
        "Does that Firecracker checkpoint update affect persistent SQLite disks, and keep going deeper on SQLite internals.",
        "offline-demo-stt",
    )


def _synthesize_demo_cadence_mp3(text: str, speaker_slot: str = "a") -> bytes:
    """Create a pleasant, gentle, voice-paced MP3 cue for offline preview when no TTS connector is live."""
    sample_rate = 22050
    words = max(4, min(70, len(text.split())))
    # Comfortable broadcast speaking pace (~0.24s/word, capped for fast local mock previews)
    duration = max(1.6, min(6.2, words * 0.16))
    base_freq = 262.0 if speaker_slot == "a" else 196.0
    harm_freq = 392.0 if speaker_slot == "a" else 293.66

    total_samples = int(sample_rate * duration)
    frames = bytearray()
    syllable_hz = 4.2 if speaker_slot == "a" else 3.3
    for i in range(total_samples):
        t = i / sample_rate
        # Soft word/syllable amplitude envelope + smooth fade in/out
        fade = min(1.0, t / 0.08, (duration - t) / 0.12)
        syllable = 0.55 + 0.45 * math.sin(2.0 * math.pi * syllable_hz * t)
        pitch_drift = 1.0 + 0.045 * math.sin(2.0 * math.pi * 1.15 * t)
        sample = (
            0.55 * math.sin(2.0 * math.pi * base_freq * pitch_drift * t)
            + 0.25 * math.sin(2.0 * math.pi * harm_freq * pitch_drift * t)
            + 0.08 * math.sin(2.0 * math.pi * base_freq * 2.0 * pitch_drift * t)
        )
        val = int(max(-1.0, min(1.0, sample * fade * syllable * 0.16)) * 32767)
        frames.extend(struct.pack("<h", val))

    with tempfile.TemporaryDirectory() as tmp:
        wav_path = Path(tmp) / "turn.wav"
        mp3_path = Path(tmp) / "turn.mp3"
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(frames))
        if shutil.which("ffmpeg"):
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    str(wav_path),
                    "-acodec",
                    "libmp3lame",
                    "-ab",
                    "96k",
                    "-ar",
                    "44100",
                    "-ac",
                    "1",
                    str(mp3_path),
                ],
                check=True,
                timeout=20,
            )
            return mp3_path.read_bytes()
        return wav_path.read_bytes()


def ping() -> dict[str, Any]:
    info = get_connector("deepgram")
    if info.mode == "mock":
        return {
            "ok": True,
            "mode": "mock",
            "detail": "Offline demo synth active (attach Deepgram connector for Aura-2 + Nova-3)",
        }
    if info.mode != "gateway" or not info.gateway_base_url:
        return {
            "ok": True,
            "mode": "fallback_tts",
            "detail": "Free neural voices active (edge-tts Ava & Andrew · attach Deepgram connector for Aura-2 + Nova-3 STT)",
        }
    return {
        "ok": True,
        "mode": "gateway",
        "detail": "Aura-2 TTS & Nova-3 STT gateway ready",
    }
