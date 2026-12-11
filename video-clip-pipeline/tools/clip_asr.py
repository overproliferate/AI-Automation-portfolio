#!/usr/bin/env python3
"""One Whisper pass (faster-whisper, CPU int8) -> word timings JSON. Run ONLY through heavy-run.sh:
  python3 clip_asr.py VIDEO OUT.json [--model medium.en] [--prompt "..."]
Output: {"source","model","duration","words":[{"w","s","e","p"}]}  (p = ASR probability)"""
import sys, json, subprocess, time, argparse, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument('video'); ap.add_argument('out')
ap.add_argument('--model', default='medium.en'); ap.add_argument('--start', type=float, default=0.0); ap.add_argument('--dur', type=float, default=None); ap.add_argument('--prompt', default=None)
A = ap.parse_args()
t0 = time.time()
raw = subprocess.run(['timeout', '900', 'ffmpeg', '-v', 'error', '-ss', str(A.start), '-t', str(A.dur if A.dur else 7200), '-i', A.video, '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'], capture_output=True).stdout
a = np.frombuffer(raw, dtype=np.float32)
from faster_whisper import WhisperModel
m = WhisperModel(A.model, device='cpu', compute_type='int8', cpu_threads=4)
segs, _ = m.transcribe(a, beam_size=5, language='en', word_timestamps=True, condition_on_previous_text=False,
                       initial_prompt=A.prompt, vad_filter=False)
words = []
for s in segs:
    for w in (s.words or []):
        words.append({'w': w.word.strip(), 's': round(w.start + A.start, 3), 'e': round(w.end + A.start, 3), 'p': round(w.probability, 3)})
    print('seg %.1f-%.1f %s' % (s.start, s.end, s.text.strip()[:70]), flush=True)
json.dump({'source': A.video, 'model': A.model, 'duration': round(len(a) / 16000, 2), 'words': words}, open(A.out, 'w'), indent=0)
print('DONE %d words in %.0fs' % (len(words), time.time() - t0))
