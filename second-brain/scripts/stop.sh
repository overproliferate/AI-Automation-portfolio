#!/usr/bin/env bash
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$ROOT/logs/supervisor.pid" ] && kill "$(cat "$ROOT/logs/supervisor.pid")" 2>/dev/null; rm -f "$ROOT/logs/supervisor.pid"
pkill -f "uvicorn api:app --app-dir $ROOT/app" 2>/dev/null
for i in $(seq 1 20); do pgrep -f "uvicorn api:app --app-dir $ROOT/app" >/dev/null || break; sleep 0.25; done
echo stopped
