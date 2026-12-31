#!/usr/bin/env bash
set -euo pipefail

# Runtime launcher for Fly.io Sprites 2.0 `sprite-env services`.
# Zero raw API keys are stored here; connectors are discovered dynamically via `sprite-env`.
APP_DIR="${APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
export DEADDROP_DATA_DIR="${DEADDROP_DATA_DIR:-/data/deaddrop}"
export DEADDROP_PUBLIC_URL="${DEADDROP_PUBLIC_URL:-https://deaddrop-fm-kmdp.sprites.app}"

mkdir -p "${DEADDROP_DATA_DIR}/episodes" "${DEADDROP_DATA_DIR}/uploads"

# Ensure Day 1 seed episode exists on first boot (no-op if episodes already present).
cd "${APP_DIR}"
"${APP_DIR}/.venv/bin/python" -c '
import os
from app import db
from app.seed_demo import seed_demo_if_empty
db.init_db()
seed_demo_if_empty(base_url=os.environ["DEADDROP_PUBLIC_URL"])
'

exec "${APP_DIR}/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8080
