#!/usr/bin/env bash
# Idempotent setup & update script for Azure Ubuntu 24.04 (9.205.31.168)
# Usage on the server:
#   git clone https://github.com/gujguygfuiyf/ai-pitu.git ~/ai-pitu
#   bash ~/ai-pitu/deploy/azure-setup.sh
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/ai-pitu}"
echo "==> Deploying AI P图 Atelier in $APP_DIR"

# 1. Verify Node 22 & Python 3.12
if ! command -v node >/dev/null 2>&1; then
  echo "ERROR: node is not installed (expected Node 22)." >&2
  exit 1
fi
echo "Node: $(node -v) | Python: $(python3 --version)"

# Ensure python3-venv exists on Ubuntu 24.04
if ! python3 -m venv --help >/dev/null 2>&1; then
  echo "==> Installing python3-venv..."
  sudo apt-get update -qq && sudo apt-get install -y -qq python3-venv
fi

# 2. Build frontend (bundles MediaPipe WASM + 4MB face_landmarker.task locally)
echo "==> Building frontend/dist..."
cd "$APP_DIR/frontend"
npm ci
node scripts/copy-mediapipe.mjs
npm run fetch-model || echo "WARN: could not fetch face_landmarker.task; will fall back to CDN in browser"
npm run build

# 3. Set up backend Python virtualenv & SQLite data directory
echo "==> Setting up backend/.venv..."
cd "$APP_DIR/backend"
if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -r requirements.txt
mkdir -p data
chmod 700 data

# 4. Prepare .env.production.local if absent (mode 600, never prints contents)
ENV_FILE="$APP_DIR/backend/.env.production.local"
if [ ! -f "$ENV_FILE" ]; then
  cp "$APP_DIR/deploy/env.production.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo ""
  echo "================================================================"
  echo "CREATED: $ENV_FILE (chmod 600)"
  echo "Fill in your real keys before starting pm2:"
  echo "  nano $ENV_FILE"
  echo "  - MINIMAX_API_KEY"
  echo "  - ALIPAY_APP_ID"
  echo "  - ALIPAY_PRIVATE_KEY (PKCS8 RSA2 2048)"
  echo "  - ALIPAY_PUBLIC_KEY  (支付宝公钥)"
  echo "  - SESSION_SECRET     (run: openssl rand -hex 32)"
  echo "================================================================"
  echo ""
else
  chmod 600 "$ENV_FILE"
  echo "==> Preserving existing $ENV_FILE (chmod 600 verified)"
fi

# 5. Start or reload pm2 if available and PORT 8765 isn't held by another service
if command -v pm2 >/dev/null 2>&1; then
  echo "==> Starting/reloading pm2 app 'ai-pitu'..."
  if pm2 describe ai-pitu >/dev/null 2>&1; then
    pm2 reload "$APP_DIR/deploy/ecosystem.config.cjs" --update-env
  else
    pm2 start "$APP_DIR/deploy/ecosystem.config.cjs"
  fi
  pm2 save
else
  echo "WARN: pm2 not found on PATH. Start manually or install with: sudo npm i -g pm2"
fi

echo ""
echo "==> Next steps:"
echo "  1) Check Caddyfile contains aipitu.9-205-31-168.sslip.io (see deploy/Caddyfile.snippet):"
echo "     grep -q 'aipitu.9-205-31-168.sslip.io' /etc/caddy/Caddyfile || sudo tee -a /etc/caddy/Caddyfile < $APP_DIR/deploy/Caddyfile.snippet"
echo "     sudo caddy validate --config /etc/caddy/Caddyfile && sudo systemctl reload caddy"
echo "  2) Fill 网址url = https://aipitu.9-205-31-168.sslip.io in Alipay Open Platform (prevents FISHING_RISK)!"
echo "  3) Run external verification:"
echo "     bash $APP_DIR/deploy/verify-live.sh https://aipitu.9-205-31-168.sslip.io"
