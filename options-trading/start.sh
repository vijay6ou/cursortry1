#!/usr/bin/env bash
# Starts Apex FO backend (8000) + frontend (5173).
# Defaults to Simulator via backend/.env (TRADING_MODE=SIM).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
export PATH="$HOME/.local/bin:$PATH"
export PYTHONPATH="$ROOT/backend:${PYTHONPATH:-}"

cd "$ROOT/backend"
uvicorn app.main:app --host 0.0.0.0 --port 8000 &
BACK_PID=$!

cd "$ROOT/frontend"
if [[ ! -d node_modules ]]; then
  npm install
fi
npm run dev -- --host 0.0.0.0 --port 5173 &
FRONT_PID=$!

cleanup() {
  kill $BACK_PID $FRONT_PID 2>/dev/null || true
}
trap cleanup EXIT

echo "Backend  http://127.0.0.1:8000  (docs /docs)"
echo "Frontend http://127.0.0.1:5173"
echo "Mode from backend/.env — Simulator by default; Go LIVE + Login when Jainam keys work"
wait
