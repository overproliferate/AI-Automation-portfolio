#!/usr/bin/env bash
# box-load-watch.sh - tiny watchdog: every 60 s logs load, memory, PSI, process counts and top-5 CPU / top-5 RSS procs
# to $JOB_GUARD_LOG_DIR/box-load.log (default: ./logs next to this script) (rotates at 2 MB, keeps 1 old copy). fsyncs so evidence survives a freeze.
# Usage: box-load-watch.sh --ensure   (start in background if not already running; safe to call anytime)
#        box-load-watch.sh --loop     (run in foreground)
LOGD=${JOB_GUARD_LOG_DIR:-$(cd "$(dirname "$0")" && pwd)/logs}; LOG=$LOGD/box-load.log; mkdir -p "$LOGD"
if [ "$1" = "--ensure" ]; then
  exec 9>/tmp/box-load-watch.lock; flock -n 9 || exit 0   # already running
  exec 9>&-
  nohup setsid "$0" --loop >/dev/null 2>&1 &
  exit 0
fi
exec 9>/tmp/box-load-watch.lock; flock -n 9 || exit 0
while :; do
  if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 2097152 ]; then mv -f "$LOG" "$LOG.1"; fi
  {
    echo "=== $(date '+%F %T %Z') load=$(cut -d' ' -f1-3 /proc/loadavg) running/total=$(cut -d' ' -f4 /proc/loadavg) $(awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}END{printf "mem_avail=%dMB/%dMB",a/1024,t/1024}' /proc/meminfo) up=$(cut -d. -f1 /proc/uptime)s"
    echo "psi cpu: $(sed -n 1p /proc/pressure/cpu) | mem: $(sed -n 2p /proc/pressure/memory) | io: $(sed -n 2p /proc/pressure/io)"
    echo "procs=$(ls /proc | grep -c '^[0-9]') ffmpeg=$(pgrep -xc ffmpeg) heavy-run=$(pgrep -fc heavy-run.sh) chrome=$(pgrep -fc chrome) zombies=$(ps -eo stat | grep -c '^Z')"
    echo "top cpu:"; ps -eo pid,pcpu,pmem,rss,etimes,args --sort=-pcpu | sed -n 2,6p | cut -c1-170
    echo "top rss:"; ps -eo pid,pcpu,pmem,rss,etimes,args --sort=-rss | sed -n 2,6p | cut -c1-170
  } >> "$LOG" 2>&1
  sync -d "$LOG" 2>/dev/null
  sleep 60
done
