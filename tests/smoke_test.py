"""End-to-end check: build the synthetic video, make reels in English and Russian,
and verify every output file. Needs FFmpeg and scikit-image (pip install scikit-image).

Run:  python tests/smoke_test.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sh(cmd: list[str]) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=ROOT).stdout


def stream_info(path: str) -> dict:
    out = json.loads(sh(["ffprobe", "-v", "error", "-print_format", "json",
                         "-show_streams", "-show_format", path]))
    v = next(s for s in out["streams"] if s["codec_type"] == "video")
    return {"w": v["width"], "h": v["height"], "dur": float(out["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in out["streams"])}


def loudness(path: str) -> float:
    err = subprocess.run(["ffmpeg", "-i", path, "-af", "ebur128", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", err)[-1])


def check_run(video: str, transcript: str, out: str, expect_audio: bool = True) -> list[dict]:
    sh([sys.executable, "-m", "reelcut", video, "--transcript", transcript,
        "-o", out, "--max", "45"])
    clips = json.load(open(os.path.join(out, "clips.json"), encoding="utf-8"))
    assert clips, "no clips made"
    for c in clips:
        info = stream_info(os.path.join(out, c["file"]))
        assert (info["w"], info["h"]) == (1080, 1920), info
        assert abs(info["dur"] - c["duration"]) < 0.25, (info["dur"], c["duration"])
        assert info["audio"] == expect_audio
        if expect_audio:
            lufs = loudness(os.path.join(out, c["file"]))
            assert -16.5 < lufs < -12, f"loudness {lufs}"
        assert os.path.getsize(os.path.join(out, c["file"].replace(".mp4", ".srt"))) > 0
    return clips


def main() -> None:
    tmp = tempfile.mkdtemp(prefix="reelcut_smoke_")
    sh([sys.executable, "tests/make_test_video.py", tmp])
    video = os.path.join(tmp, "talk.mp4")

    for lang in ("en", "ru"):
        clips = check_run(video, os.path.join(tmp, f"transcript_{lang}.json"),
                          os.path.join(tmp, f"out_{lang}"))
        print(f"ok   {lang}: {len(clips)} reels, 1080x1920, loudness about -14 LUFS")

    # Other shapes of input: 720p, portrait phone video, no audio track.
    variants = {
        "720p": ["-vf", "scale=1280:720"],
        "portrait": ["-vf", "crop=608:1080:500:0"],
        "silent": ["-an"],
    }
    for name, args in variants.items():
        path = os.path.join(tmp, f"{name}.mp4")
        sh(["ffmpeg", "-y", "-v", "error", "-i", video, *args, "-c:v", "libx264",
            "-preset", "veryfast", path])
        check_run(path, os.path.join(tmp, "transcript_en.json"),
                  os.path.join(tmp, f"out_{name}"), expect_audio=name != "silent")
        print(f"ok   {name} input")
    print(f"all smoke checks passed; files in {tmp}")


if __name__ == "__main__":
    main()
