"""YouTube-ready 1280x720 waveform MP4 renderer using ffmpeg (FR-9)."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.config import ASSETS_DIR


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


def render_waveform_mp4(
    audio_path: Path,
    out_mp4: Path,
    show_name: str,
    episode_title: str,
    subtitle: str = "Personal Radio · Zero API Keys on Sprite",
) -> Path | None:
    """Render a 1280x720 MP4 combining studio backdrop + reactive amber waveform."""
    if not shutil.which("ffmpeg") or not audio_path.exists():
        return None

    with tempfile.TemporaryDirectory() as tmp:
        bg_path = Path(tmp) / "bg.png"
        canvas = Image.new("RGB", (1280, 720), (22, 19, 16))
        draw = ImageDraw.Draw(canvas)

        base_art = ASSETS_DIR / "cover_base.jpg"
        if base_art.exists():
            art = Image.open(base_art).convert("RGB").resize((360, 360), Image.Resampling.LANCZOS)
            canvas.paste(art, (76, 96))
            draw.rectangle([75, 95, 436, 456], outline=(224, 159, 78), width=2)

        f_badge = _font(20)
        f_title = _font(44)
        f_sub = _font(24)

        draw.text((488, 128), f"{show_name.upper()}  ·  ON AIR", fill=(224, 159, 78), font=f_badge)

        # Wrap episode title neatly
        words = episode_title.split()
        lines: list[str] = []
        cur = ""
        for w in words:
            if len(cur) + len(w) + 1 <= 26:
                cur = f"{cur} {w}".strip()
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        y = 182
        for ln in lines[:3]:
            draw.text((488, y), ln, fill=(241, 233, 220), font=f_title)
            y += 56

        draw.text((488, y + 20), subtitle[:54], fill=(185, 171, 150), font=f_sub)
        draw.line([(76, 512), (1204, 512)], fill=(70, 58, 46), width=2)
        draw.text(
            (76, 658),
            "Vote on segments & leave voice feedback via links in description.",
            fill=(160, 148, 132),
            font=_font(18),
        )
        canvas.save(str(bg_path), format="PNG")

        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        # Overlay amber audio waveform along bottom band (1128x110)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-loop", "1", "-i", str(bg_path),
                "-i", str(audio_path),
                "-filter_complex",
                "[1:a]showwaves=s=1128x110:mode=cline:colors=0xe09f4e|0xc87d4b:rate=15[wave];"
                "[0:v][wave]overlay=76:532:shortest=1[v]",
                "-map", "[v]", "-map", "1:a",
                "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "28", "-maxrate", "1200k", "-bufsize", "2400k", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-shortest",
                str(out_mp4),
            ],
            check=True,
            timeout=240,
        )
    return out_mp4
