# Video clip pipeline: long-form video -> captioned vertical clips

Cuts 1080x1920, 30 fps Shorts/Reels from finished long-form videos. A pick (which segment of which master) goes in; a rendered clip plus
captions, cover image, contact sheet, metadata and a **QA report** come out. Cuts are snapped to real silence and verified against **Whisper word timings**.

The GIF below is a preview of a real AI-generated 9:16 UGC video ad produced with this pipeline. The runnable example in this folder still uses the synthetic demo master from `examples/make_demo_master.sh`.

![Preview of a real AI-generated 9:16 UGC video ad from the pipeline](../docs/media/video-clip-pipeline.gif)

## Stack
Python, `ffmpeg`/`ffprobe`, `numpy`, `Pillow`, `faster-whisper` (CPU, int8) for word timings and ASR QA.

## What it does
- **Silence-snapped cuts:** in/out points move to a measured silent run (10 ms RMS energy), keeping short lead/tail room, so no word is clipped.
  Word timings from Whisper prove no word straddles the cut.
- **Layout and captions:** a 16:9 inset over a blurred or solid fill, hook text for the first seconds, static title, captions built from the master's SRT, end card. Text stays inside platform safe zones (checked by rendering the text layer alone and measuring its bounding box).
- **Audio:** never sped up or time-stretched; gain to -14 LUFS, limiter with a true-peak ceiling, short fades.
- **QA (`.qa.json`, `.qa-asr.json`):** duration, loudness/true peak, decode errors, cut evidence, caption sync, first sentence, safe zones, brightness cap, cover, no-speedup check; then a Whisper pass that confirms the expected first and last words are actually heard in the rendered clip.
- **ffmpeg guard:** every ffmpeg call goes through `run_ff`. Unbounded lavfi sources (`color`, `testsrc`, ...) or calls without `-t`/`-shortest`/`-frames:v` raise *before* running, and each call runs under `timeout`. (Added after an unbounded generator froze a shared machine.)

## Run
Everything below is run from this folder. A synthetic demo master (no real footage) is generated for you:
```bash
pip install numpy pillow faster-whisper     # ffmpeg must be on PATH
bash examples/make_demo_master.sh           # writes examples/demo/ (git-ignored)
python3 tools/clip.py list
python3 tools/clip.py snap --id DEMO-A      # silence-snapped in/out with evidence
python3 tools/clip.py render --id DEMO-A    # render + non-ASR QA + cover + contact sheet + metadata -> renders/
python3 tools/clip.py qa-asr --id DEMO-A    # Whisper word-preservation + caption-sync check
python3 tools/clip_asr.py MASTER.mp4 OUT.words.json   # word timings for a new master
```
Heavy steps (renders, Whisper) can be queued one at a time with `../agent-ops-tooling/job-guard/heavy-run.sh -- <command>`.
Configuration: `tools/profiles.json` (fonts, colours, layout, end card, banned words per channel profile; the shipped profiles are generic examples) and `picks/longform-clip-picks.json`.
Env (optional): `CLIP_ROOT`, `CLIP_FONTDIR`, `CLIP_FF_THREADS`.

## Architecture note
`clip.py` is one script with subcommands: `snap` (audio analysis) -> `render` (ASS subtitle file + one ffmpeg filter graph + loudness-targeted retries) -> QA -> sidecars;
`qa-asr` re-transcribes the output. Picks are data, not code, so a human or another agent chooses *what* to cut and the tool does no scoring.
Nothing is uploaded or scheduled; output is drafts for human review.
