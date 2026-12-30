#!/usr/bin/env bash
set -euo pipefail

# Register a Sprites 2.0 daily cron Automation to wake the Sprite and produce the morning show.
SPRITE_NAME="${1:-deaddrop-fm}"
CRON_EXPR="${2:-0 1 * * *}" # 01:00 UTC = 06:30 IST

echo "==> Registering Sprites 2.0 automation '${SPRITE_NAME}-daily' (${CRON_EXPR} UTC)"
fly sprites automations create "${SPRITE_NAME}" \
  --name "deaddrop-daily" \
  --schedule "${CRON_EXPR}" \
  --command "cd /home/sprite/deaddrop-fm && DEADDROP_DATA_DIR=/data/deaddrop ./.venv/bin/python -m app.pipeline.produce"

echo "==> Done! Your sleeping Sprite will wake daily, build the show, archive to Box, and sleep again."
