#!/usr/bin/env bash
set -euo pipefail

# Setup DeadDrop FM inside a Fly.io Sprite (Sprites 2.0, Ubuntu/Debian).
APP_DIR="${APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DATA_DIR="${DEADDROP_DATA_DIR:-/data/deaddrop}"

echo "==> Installing ffmpeg & system packages"
sudo apt-get update -qq
sudo apt-get install -y -qq ffmpeg python3-venv fonts-dejavu-core

echo "==> Creating Python virtualenv & installing dependencies"
python3 -m venv "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/pip" install --upgrade pip -q
"${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt" -q

echo "==> Preparing persistent data directory at ${DATA_DIR}"
sudo mkdir -p "${DATA_DIR}/episodes" "${DATA_DIR}/uploads"
sudo chown -R "$(whoami):$(whoami)" "${DATA_DIR}"

echo "==> Discovering granted Sprites connectors (no raw API keys needed)"
if command -v sprite-env >/dev/null 2>&1; then
  for p in workos github box pinecone deepgram openrouter anthropic youtube; do
    echo "  - ${p}:"
    sprite-env connectors find "${p}" --json 2>/dev/null | head -c 180 || true
    echo ""
  done
fi

echo "==> Installing systemd unit (deaddrop-fm.service)"
sudo tee /etc/systemd/system/deaddrop-fm.service >/dev/null <<EOF
[Unit]
Description=DeadDrop FM Personal Podcast Agent
After=network-online.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=${APP_DIR}
Environment=DEADDROP_DATA_DIR=${DATA_DIR}
Environment=DEADDROP_MOCK=0
ExecStart=${APP_DIR}/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8080
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now deaddrop-fm.service
echo "==> DeadDrop FM is live on :8080. Zero raw API keys stored on disk!"
