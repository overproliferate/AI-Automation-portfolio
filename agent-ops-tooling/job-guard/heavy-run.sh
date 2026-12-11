#!/usr/bin/env bash
# heavy-run.sh - shared guard for heavy jobs (video renders, bulk downloads, ML, big encodes).
# Usage:  heavy-run.sh [-n NAME] [-s SLOTS] [-m MIN_FREE_MB] -- command args...
#   - only SLOTS (default 1) heavy jobs run at once machine-wide (flock queue, FIFO-ish)
#   - waits until MemAvailable >= MIN_FREE_MB (default 5000) so a render can't OOM the machine
#   - runs at nice 15, ionice idle, pinned to cores 2..N-1 (cores 0-1 stay free for box services)
#   - gives up waiting after HEAVY_RUN_TIMEOUT seconds (default 10800) and runs anyway (never deadlocks)
# Nested calls (HEAVY_RUN_ACTIVE set) skip the queue and just run.
NAME=heavy; SLOTS=1; MINFREE=${HEAVY_MIN_FREE_MB:-5000}
while [ $# -gt 0 ]; do case "$1" in -n) NAME=$2; shift 2;; -s) SLOTS=$2; shift 2;; -m) MINFREE=$2; shift 2;; --) shift; break;; *) break;; esac; done
[ $# -gt 0 ] || { sed -n 2,10p "$0"; exit 2; }
TOOLS="$(cd "$(dirname "$0")" && pwd)"; LOGD=${JOB_GUARD_LOG_DIR:-$TOOLS/logs}; LOG=$LOGD/heavy-run.log; mkdir -p "$LOGD" /tmp/heavy-run 2>/dev/null
log(){ echo "[$(date '+%F %T %Z')] pid=$$ name=$NAME $*" >> "$LOG"; }
[ -x "$TOOLS/box-load-watch.sh" ] && "$TOOLS/box-load-watch.sh" --ensure >/dev/null 2>&1
N=$(nproc); if [ "$N" -ge 6 ]; then CPUS="2-$((N-1))"; else CPUS="0-$((N-1))"; fi
run(){ exec nice -n 15 ionice -c3 taskset -c "$CPUS" "$@"; }
[ -n "$HEAVY_RUN_ACTIVE" ] && run "$@"
export HEAVY_RUN_ACTIVE=1
T0=$(date +%s); TMO=${HEAVY_RUN_TIMEOUT:-10800}; got=0; lockfd=
while :; do
  for i in $(seq 1 "$SLOTS"); do
    exec {lockfd}>/tmp/heavy-run/slot$i.lock
    if flock -n $lockfd; then got=1; break; fi
    exec {lockfd}>&-
  done
  [ $got = 1 ] && break
  [ $(( $(date +%s) - T0 )) -ge "$TMO" ] && { log "WAIT TIMEOUT after ${TMO}s, running anyway"; break; }
  [ -z "$logged" ] && { log "queued (all $SLOTS slot(s) busy): $*"; logged=1; }
  sleep 5
done
while :; do
  avail=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo)
  [ "$avail" -ge "$MINFREE" ] && break
  [ $(( $(date +%s) - T0 )) -ge "$TMO" ] && { log "MEM WAIT TIMEOUT (avail ${avail}MB), running anyway"; break; }
  [ -z "$mlogged" ] && { log "waiting for memory: avail=${avail}MB < ${MINFREE}MB"; mlogged=1; }
  sleep 10
done
log "start (waited $(( $(date +%s) - T0 ))s, cpus=$CPUS): $*"
run "$@"
