"""Pure helpers from the clip pipeline. No video files and no ffmpeg process."""
import importlib.util
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLIP_PATH = ROOT / "video-clip-pipeline" / "tools" / "clip.py"
os.environ.setdefault("CLIP_ROOT", str(ROOT / "video-clip-pipeline"))
_spec = importlib.util.spec_from_file_location("portfolio_clip", CLIP_PATH)
clip = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(clip)

FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def test_ff_guard_rejects_an_unbounded_lavfi_source():
    with pytest.raises(AssertionError):
        clip.ff_guard(["ffmpeg", "-f", "lavfi", "-i", "color=c=black:s=16x16", "out.mp4"])


def test_ff_guard_allows_a_bounded_call():
    clip.ff_guard(["ffmpeg", "-t", "1", "-f", "lavfi", "-i", "color=c=black:s=16x16:d=1", "out.mp4"])


def test_ff_guard_ignores_ffprobe():
    clip.ff_guard(["ffprobe", "-i", "clip.mp4"])


def test_run_ff_closes_stdin(monkeypatch):
    seen = {}

    class _Result:
        returncode = 0
        stdout = b""
        stderr = b""

    def fake_run(cmd, capture_output, text):
        seen["cmd"] = cmd
        return _Result()

    monkeypatch.setattr(clip.subprocess, "run", fake_run)
    clip.run_ff(["ffmpeg", "-t", "1", "-f", "lavfi", "-i", "color=c=black:s=16x16:d=1", "out.mp4"])
    assert seen["cmd"][0] == "timeout"
    assert "-nostdin" in seen["cmd"]
    assert "-threads" in seen["cmd"]


def test_timecode_helpers():
    assert clip.tc(0) == "00:00:00,000"
    assert clip.tc(1.2) == "00:00:01,200"
    assert clip.tc(1.2, ".") == "00:00:01.200"
    assert clip.actc(1.2) == "0:00:01.20"
    assert clip.hexrgb("#FFB020") == (255, 176, 32)
    assert clip.ass_c("#FFB020") == "&H0020B0FF"
    assert clip.norm("Hello, World's") == ["hello", "world's"]


def test_parse_srt(tmp_path):
    path = tmp_path / "demo.srt"
    path.write_text("1\n00:00:01,200 --> 00:00:02,500\nexample demo words\n\n", encoding="utf-8")
    cues = clip.parse_srt(str(path))
    assert len(cues) == 1
    assert cues[0][2] == "example demo words"
    assert cues[0][0] == pytest.approx(1.2)
    assert cues[0][1] == pytest.approx(2.5)


def test_tmap_subtracts_removed_spans():
    job = {"tin": 10.0, "removed": [[12.0, 14.0]]}
    assert clip.tmap(job, 15.0) == pytest.approx(3.0)
    assert clip.tmap(job, 11.0) == pytest.approx(1.0)


def test_wrap_lines_and_build_caps():
    if not FONT.exists():
        pytest.skip("DejaVu font is not installed")
    from PIL import ImageFont

    font = ImageFont.truetype(str(FONT), 40)
    assert clip.wrap_lines("hello", font, 500, 2) == ["hello"]
    assert clip.wrap_lines("aa bb cc", font, 1, 1) is None
    prof = json.loads((ROOT / "video-clip-pipeline" / "tools" / "profiles.json").read_text())["channel_a"]
    caps = clip.build_caps([(4.5, 5.5, "example demo words"), (0.2, 0.8, "before")], 4.0, 16.0, prof)
    assert len(caps) == 1
    assert caps[0][2] == "example demo words"
    assert caps[0][0] == pytest.approx(0.5)


def test_write_sidecars_round_trip(tmp_path):
    base = tmp_path / "clip"
    clip.write_sidecars([(0.5, 1.5, "example demo words")], str(base))
    cues = clip.parse_srt(str(base) + ".en.srt")
    assert cues[0][2] == "example demo words"
    assert "WEBVTT" in (Path(str(base) + ".en.vtt")).read_text(encoding="utf-8")
