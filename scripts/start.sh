#!/usr/bin/env bash
# Single-process production-style start: build the SPA, then serve it from
# FastAPI at http://127.0.0.1:8000 (no separate web server needed).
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
npm run build
cd "$ROOT/backend"
exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
