#!/usr/bin/env bash
# Generates a tiny SYNTHETIC "master" (test pattern + tone bursts separated by silence) with matching word timings and SRT,
# so the pipeline can be exercised without any real footage. Output goes to examples/demo/ (git-ignored).
set -euo pipefail
cd "$(dirname "$0")"; mkdir -p demo
# 24 s, 1920x1080 test pattern; 220 Hz tone for 3 s out of every 4 s -> silence gaps the cutter can snap to.
timeout 120 ffmpeg -v error -y -f lavfi -i "testsrc2=s=1920x1080:r=30:d=24" \
  -f lavfi -i "aevalsrc='0.3*sin(2*PI*220*t)*between(mod(t,4),0,3)':s=44100:d=24" \
  -t 24 -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -shortest demo/demo_master.mp4
python3 - <<'PY'
import json
words, srt = [], []
for i in range(6):                       # one burst every 4 s, 3 words each
    t0 = i * 4.0
    for j, w in enumerate(["example", "demo", "words"]):
        words.append({"w": w, "s": round(t0 + 0.2 + j * 0.9, 3), "e": round(t0 + 0.2 + j * 0.9 + 0.7, 3), "p": 0.99})
    def tc(x): ms = int(x * 1000); return "00:00:%02d,%03d" % (ms // 1000, ms % 1000)
    srt.append("%d\n%s --> %s\nexample demo words\n" % (i + 1, tc(t0 + 0.2), tc(t0 + 2.9)))
json.dump({"source": "demo_master.mp4", "model": "synthetic", "duration": 24.0, "words": words}, open("demo/demo.words.json", "w"))
open("demo/demo.srt", "w").write("\n".join(srt))
PY
echo "demo master + words + srt written to examples/demo/"
