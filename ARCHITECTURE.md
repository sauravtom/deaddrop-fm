# DeadDrop FM Architecture & Sprites Security Proof

## Why Sprites 2.0 Fits This Agent Natively
- **Zero API Keys on Disk:** Every external API call routes through the **Sprites Connector Gateway** (`http://sprite.internal/v1/gateway/...`), discovered dynamically via `sprite-env connectors find <provider> --json`. Credentials never enter process `env`, files, logs, or LLM context windows.
- **Persistent 100 GB ext4 Disk:** Holds SQLite (`WAL` mode), synthesized `episode.mp3`, YouTube-ready `episode.mp4`, JSON chapters, transcripts, and cover art across sleep/wake cycles.
- **Auto-Sleep & Wake + Automations:** The Sprite sleeps when idle (near-zero compute) and wakes automatically when:
  1. A **Sprites 2.0 Automation** cron fires each morning (`scripts/setup_automation.sh`),
  2. A podcast app polls `/feed.xml`, or
  3. A listener taps a 1-tap feedback link inside their show notes.
- **Keep-Awake Lease:** During `ffmpeg` rendering & synthesis, `sprite_keep_awake_lease()` holds `PUT /v1/tasks` on `/.sprite/api.sock` so auto-sleep never pauses mid-render.

## Least-Privilege Connector Allowlists
| Connector | Allowed Endpoints | Role |
|---|---|---|
| `github` | `GET /user`, `GET /user/starred`, `GET /repos/*/releases*`, `GET /repos/*/issues*` | Read-only Beat polling |
| `box` | `GET/POST /2.0/folders*`, `GET /2.0/files/*/content`, `POST /upload/files/content` | Reads `/DeadDrop/Inbox`; archives MP3 + show notes to `/DeadDrop/Archive` |
| `pinecone` | `GET /indexes*`, `POST /embed`, `POST /rerank`, `POST /*/vectors/*`, `POST /*/query` | Deduplication, storyline threading, listener taste memory |
| `deepgram` | `POST /v1/speak*` (`Aura-2`), `POST /v1/listen*` (`Nova-3`) | 2-host TTS voices + live Interrupt Host & voice-note STT |
| `llm` | `POST /v1/chat/completions` or `POST /v1/messages` | Structured 2-host scriptwriter + in-character call-in replies |
| `youtube` *(P1)* | `POST /upload/youtube/v3/videos*`, `POST /youtube/v3/playlistItems*` | Publishes waveform MP4 episodes into a YouTube playlist |

## Verified Connector Implementation Details
1. **Pinecone Connector:** Index creation (`POST /indexes`) is blocked by the gateway (`403`). Pre-create `deaddrop-memory` once in the Pinecone console; upsert/query/embed run cleanly through the connector.
2. **Box Connector:** Uploads target `POST {gw}/upload/files/content` (not `/2.0/files/content`), and the multipart `attributes` field **must** precede `file` (enforced by `build_multipart_ordered()` in `app/connectors/base.py`).
3. **Strict Timeouts:** All outbound HTTP calls enforce short deadlines so one slow RSS source can never stall the morning run.
4. **Prompt-Injection Defense:** Untrusted web/RSS/Box text is wrapped in `<untrusted_source>` delimiters and strictly prohibited from overriding producer instructions; even if tricked, zero raw secrets exist to exfiltrate.
5. **Bot-Prefetch-Safe Show-Note Links:** `GET /f/{episode_id}/{seq}` displays a 1-tap confirmation form rather than mutating state on GET, preventing email/podcast scanners from corrupting your taste profile.
