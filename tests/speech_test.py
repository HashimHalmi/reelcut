"""Full run with real speech, Whisper included.

Speaks the English and Russian test scripts with espeak-ng (a free, offline
speech synthesiser), puts the audio on the test video, and runs reelcut with
no transcript given, so Whisper must hear the words itself.

Needs FFmpeg, espeak-ng and scikit-image. On Ubuntu: sudo apt install espeak-ng
Run:  python tests/speech_test.py [--model small]
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from make_test_video import EN, PAUSES, RU, make_video  # noqa: E402

VOICES = {"en": ("en-us", EN), "ru": ("ru", RU)}


def speak(lang: str, out_wav: str, tmp: str) -> float:
    """One WAV per sentence, joined with the same pauses as the hand-timed test."""
    voice, sentences = VOICES[lang]
    parts = []
    for i, (sentence, pause) in enumerate(zip(sentences, PAUSES)):
        wav = os.path.join(tmp, f"{lang}_{i:02d}.wav")
        subprocess.run(["espeak-ng", "-v", voice, "-s", "150", "-w", wav, sentence], check=True)
        parts.append((wav, pause))
    list_file = os.path.join(tmp, f"{lang}_list.txt")
    silence = os.path.join(tmp, "silence_{:.1f}.wav")
    with open(list_file, "w") as f:
        for wav, pause in parts:
            sil = silence.format(pause)
            if not os.path.exists(sil):
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                                "anullsrc=r=22050:cl=mono", "-t", str(pause), sil], check=True)
            f.write(f"file '{wav}'\nfile '{sil}'\n")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", list_file,
                    "-ar", "48000", out_wav], check=True)
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", out_wav], capture_output=True, text=True, check=True)
    return float(out.stdout)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="small")
    ap.add_argument("--keep", help="copy outputs to this folder")
    ap.add_argument("--video-only", metavar="PATH",
                    help="only write a spoken English test video to PATH, run nothing")
    args = ap.parse_args()

    import cv2
    from skimage import data

    tmp = tempfile.mkdtemp(prefix="reelcut_speech_")
    face_png = os.path.join(tmp, "face.png")
    cv2.imwrite(face_png, cv2.resize(cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR), (900, 900)))

    if args.video_only:
        wav = os.path.join(tmp, "en.wav")
        duration = speak("en", wav, tmp)
        silent = os.path.join(tmp, "silent.mp4")
        make_video(silent, round(duration + 0.5, 1), face_png)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", silent, "-i", wav, "-map", "0:v",
                        "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-shortest", args.video_only],
                       check=True)
        print(f"wrote {args.video_only} ({duration:.0f}s of speech)")
        return

    failures = []
    for lang in ("en", "ru"):
        wav = os.path.join(tmp, f"{lang}.wav")
        duration = speak(lang, wav, tmp)
        silent_video = os.path.join(tmp, f"{lang}_silent.mp4")
        make_video(silent_video, round(duration + 0.5, 1), face_png)
        video = os.path.join(tmp, f"talk_{lang}.mp4")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", silent_video, "-i", wav,
                        "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
                        "-shortest", video], check=True)

        out = os.path.join(tmp, f"out_{lang}")
        print(f"--- {lang}: {duration:.0f}s of speech, running reelcut with Whisper '{args.model}'",
              flush=True)
        subprocess.run([sys.executable, "-m", "reelcut", video, "-o", out, "--max", "45",
                        "--model", args.model], check=True, cwd=ROOT)

        transcript = json.load(open(os.path.join(out, "transcript.json"), encoding="utf-8"))
        clips = json.load(open(os.path.join(out, "clips.json"), encoding="utf-8"))
        n_words = len(transcript["words"])
        expected = sum(len(s.split()) for s in VOICES[lang][1])
        print(f"    detected language: {transcript['language']}, words heard: {n_words} of "
              f"{expected}, reels: {len(clips)}")
        for c in clips:
            print(f"    {c['file']}: {c['duration']}s  \"{c['title']}\"")
        if transcript["language"] != lang:
            failures.append(f"{lang}: detected {transcript['language']}")
        if n_words < expected * 0.7:
            failures.append(f"{lang}: only {n_words} of {expected} words heard")
        if not clips:
            failures.append(f"{lang}: no reels made")
        for c in clips:
            if not os.path.getsize(os.path.join(out, c["file"])):
                failures.append(f"{lang}: {c['file']} is empty")
        if args.keep:
            dest = os.path.join(args.keep, lang)
            os.makedirs(dest, exist_ok=True)
            for name in os.listdir(out):
                subprocess.run(["cp", os.path.join(out, name), dest], check=True)
            subprocess.run(["cp", video, args.keep], check=True)

    if failures:
        print("FAILED:\n  " + "\n  ".join(failures))
        sys.exit(1)
    print("speech test passed")


if __name__ == "__main__":
    main()
