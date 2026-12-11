#!/usr/bin/env bash
# ffmpeg shim (install by symlinking it as ffmpeg somewhere first on PATH). Real binary: /usr/bin/ffmpeg (override with FFMPEG_REAL).
# Box-wide cap on concurrent ffmpeg encodes (FFMPEG_SLOTS, default 2), nice 15 + ionice idle + cores 2..N-1.
# Never deadlocks: if no slot frees up in time it runs anyway (60 s when part of a pipe, else 20 min).
# Bypass: FFMPEG_NO_GUARD=1 or call /usr/bin/ffmpeg directly. Short info calls (-version, -h, -codecs...) pass straight through.
REAL=${FFMPEG_REAL:-/usr/bin/ffmpeg}
[ -n "$FFMPEG_NO_GUARD" ] && exec "$REAL" "$@"
have_in=0; for a in "$@"; do case "$a" in -i) have_in=1;; esac; done
[ $have_in = 1 ] || exec "$REAL" "$@"
N=$(nproc); if [ "$N" -ge 6 ]; then CPUS="2-$((N-1))"; else CPUS="0-$((N-1))"; fi
SLOTS=${FFMPEG_SLOTS:-2}; TMO=1200; { [ -p /dev/stdin ] || [ -p /dev/stdout ]; } && TMO=60
mkdir -p /tmp/heavy-run 2>/dev/null
TOOLS="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
[ -x "$TOOLS/box-load-watch.sh" ] && "$TOOLS/box-load-watch.sh" --ensure >/dev/null 2>&1
T0=$(date +%s); got=0
while :; do
  for i in $(seq 1 "$SLOTS"); do
    exec {fd}>/tmp/heavy-run/ffmpeg-slot$i.lock
    if flock -n $fd; then got=1; break 2; fi
    exec {fd}>&-
  done
  [ $(( $(date +%s) - T0 )) -ge $TMO ] && break
  sleep 1
done
exec nice -n 15 ionice -c3 taskset -c "$CPUS" "$REAL" "$@"
