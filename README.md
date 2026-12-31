# DeadDrop FM

**A personal, self-evolving podcast agent running on Fly.io Sprites — with zero API keys on disk.**

Built for **Fly.io Hack-mas 2026** (targeting Grand Prize + **WorkOS**, **Box**, **Pinecone**, and **Deepgram** partner prizes).

## What It Does
- **Guided 4-step Onboarding (Apple News style):**
  1. **Listen immediately:** Play a real sample episode right on the welcome screen before signing up.
  2. **Create account via WorkOS AuthKit** (zero WorkOS API key on disk; falls back to an instant Demo AuthKit session locally).
  3. **Pick topics** from bold Apple News-style curated tiles (*AI & Agents*, *Cloud & MicroVMs*, *Open Source*, *SQLite & Data*, etc.) or add custom topics, RSS URLs, and GitHub repos.
  4. **Connect zero-key Sprites connectors** and hit **Create My Podcast** → instantly outputs a **Video / YouTube Playlist URL** (`youtube.com/playlist?list=...` when YouTube custom connector is attached, or `/playlist/<slug>` local preview) and a copyable **Podcast 2.0 RSS Feed URL**.
- **Thorough zero-key news sourcing (inspired by [Thysrael/Horizon](https://github.com/Thysrael/Horizon), MIT):** Polls **Hacker News w/ top comments**, **Bluesky** (`public.api.bsky.app` feeds + `api.bsky.app` search), **Mastodon**, **Google News RSS**, **GDELT**, **Reddit** (+ top comments), custom RSS/Atom feeds, GitHub stars/repos, and **Box** (`/DeadDrop/Inbox`). Applies editorial **Processing Profiles** (`tech-news`, `tech-blog`, `finance-news`, `science-news`, `ai-creator`), **HTTP `429 Retry-After` handling**, and **balanced digest quotas** so hosts quote real community debate without letting one noisy source dominate.
- **Remembers storylines across days:** Tracks ongoing threads and deduplicates headlines in **Pinecone** so hosts connect today's update to earlier episodes.
- **Produces a real 2-host radio show:** Writes crisp banter between **Maya** and **Devon**, synthesizes voices with **Deepgram Aura-2**, mixes procedural intro/bumper/outro cues with `ffmpeg` loudness normalization, renders a `1400×1400` PNG cover and a `1280×720` **YouTube waveform MP4**, and archives MP3 + show notes to **Box** (`/DeadDrop/Archive`).
- **Plays anywhere:**
  - **Any podcast app** (Apple Podcasts, Pocket Casts, Overcast, AntennaPod): paste your private `/feed.xml?token=...` (supports HTTP `206` byte-range scrubbing + Podcast 2.0 JSON Chapters & Transcripts).
  - **Spotify:** submit your `/feed.xml?token=...` URL once to [Spotify for Creators](https://creators.spotify.com/) so every new episode auto-syncs to Spotify.
  - **YouTube Playlist:** downloads directly as a `1280×720` reactive-waveform MP4, or auto-uploads via the optional YouTube Data API v3 custom connector.
- **Learns from feedback everywhere:** Every episode's RSS show notes embed 1-tap `More like this` / `Less of this` links (bot-prefetch safe) plus a **Deepgram Nova-3** voice-note page. Tomorrow's hosts explicitly acknowledge your feedback and shift topic weights.
- **Interrupt Host (Live Line 1):** Pause mid-episode in the Broadcast Studio, ask a follow-up by voice or text, and hear Devon answer in character using the active transcript slice + Pinecone memory before resuming playback.

## Quickstart (Local Preview / Offline Demo Mode)
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8080
```
On first boot without Sprites connectors, DeadDrop FM starts in **demo mode** (clearly labeled in the UI), seeds **Day 1 Episode** + **2 pending show-note feedback items**, and lets you click **Generate Next Episode** to immediately hear and see the adaptive follow-up!

## Deploying to Fly.io Sprites (Live Zero-Key Mode)
1. **Create a Sprite & attach connectors** in the Fly.io dashboard (`github`, `box`, `pinecone`, `deepgram`, and `openrouter` or `anthropic`). Pre-create the Pinecone index `deaddrop-memory` once in the Pinecone console.
2. **Run setup inside the Sprite:**
   ```bash
   chmod +x scripts/setup_sprite.sh scripts/setup_automation.sh
   ./scripts/setup_sprite.sh
   ```
3. **Register daily wake cron (optional):**
   ```bash
   ./scripts/setup_automation.sh <sprite-name> "0 1 * * *"
   ```
4. **Verify zero secrets:** Run `env | grep -iE 'key|token|secret'` inside the Sprite (empty!) and open the **Memory & Proof** tab in Studio.

## Running Tests
```bash
pytest -v
# or without pytest:
python3 -m unittest discover -s tests -v
```

See [ARCHITECTURE.md](./ARCHITECTURE.md) for connector path allowlists and verified Sprites 2.0 implementation details.
