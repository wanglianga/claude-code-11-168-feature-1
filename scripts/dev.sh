#!/usr/bin/env bash
# Local dev: backend on 8000 (serves built SPA if frontend/dist exists),
# vite on 5173 with /api proxy. Ctrl-C stops both.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
if [ ! -d .venv ]; then
  /opt/python-3.12/bin/python3 -m venv .venv
  .venv/bin/pip install -q --index-url https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
fi
cd "$ROOT/frontend"
if [ ! -d node_modules ]; then
  npm install --registry=https://registry.npmmirror.com --no-audit --no-fund
fi
cd "$ROOT/backend"
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload &
BACK=$!
cd "$ROOT/frontend"
npm run dev &
FRONT=$!
trap 'kill $BACK $FRONT 2>/dev/null || true' EXIT INT TERM
wait
