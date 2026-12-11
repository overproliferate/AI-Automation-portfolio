#!/usr/bin/env bash
# Starts the Second Brain API + dashboard in the background on 127.0.0.1:8815 and keeps it alive.
# Idempotent: safe to run again. Stop with scripts/stop.sh.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${BRAIN_PORT:-8815}"
mkdir -p "$ROOT/logs" "$ROOT/data"
# Self-heal after a box replacement: the venv is not always carried over.
if [ ! -x "$ROOT/venv/bin/python" ]; then
  echo "venv missing, rebuilding" >> "$ROOT/logs/api.log"
  python3 -m venv "$ROOT/venv" && "$ROOT/venv/bin/pip" install -q -r "$ROOT/requirements.txt" >> "$ROOT/logs/api.log" 2>&1
fi
# Clear a stale supervisor pid left from a previous box.
if [ -f "$ROOT/logs/supervisor.pid" ] && ! kill -0 "$(cat "$ROOT/logs/supervisor.pid")" 2>/dev/null; then rm -f "$ROOT/logs/supervisor.pid"; fi
if [ -f "$ROOT/logs/supervisor.pid" ] && kill -0 "$(cat "$ROOT/logs/supervisor.pid")" 2>/dev/null; then
  echo "already running (supervisor pid $(cat "$ROOT/logs/supervisor.pid")) -> http://127.0.0.1:$PORT"; exit 0
fi
[ -f "$ROOT/data/brain.db" ] || "$ROOT/venv/bin/python" "$ROOT/app/seed_example.py" >> "$ROOT/logs/seed.log" 2>&1
nohup bash -c '
  while true; do
    "'"$ROOT"'/venv/bin/python" -m uvicorn api:app --app-dir "'"$ROOT"'/app" --host 127.0.0.1 --port '"$PORT"' --log-level warning >> "'"$ROOT"'/logs/api.log" 2>&1
    echo "$(date -Is) api exited, restarting in 3s" >> "'"$ROOT"'/logs/api.log"; sleep 3
  done' > /dev/null 2>&1 &
echo $! > "$ROOT/logs/supervisor.pid"
for i in $(seq 1 30); do
  curl -fs "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && { echo "up -> http://127.0.0.1:$PORT (dashboard at /, token in $ROOT/data/api_token)"; exit 0; }
  sleep 0.5
done
echo "failed to come up; see $ROOT/logs/api.log"; exit 1
