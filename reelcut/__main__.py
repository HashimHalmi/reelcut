"""Command line: python -m reelcut VIDEO [options]"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__
from .captions import shift_words, write_ass, write_srt
from .media import probe, require_ffmpeg
from .picker import Clip, padded_bounds, pick_clips, split_sentences
from .reframe import plan_crop, plan_for_speakers
from .speakers import plan_speakers
from .render import render_clip
from .transcribe import load_transcript, save_transcript, transcribe


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="reelcut",
        description="Turn a long talking video (English or Russian) into short captioned 9:16 reels.",
    )
    p.add_argument("video", help="input video file (mp4, mov, mkv, webm ...)")
    p.add_argument("-o", "--out", default="out", help="output folder (default: out)")
    p.add_argument("-n", "--clips", type=int, default=3, help="how many reels to make (default: 3)")
    p.add_argument("--min", dest="min_len", type=float, default=20, help="shortest reel in seconds (default: 20)")
    p.add_argument("--max", dest="max_len", type=float, default=60, help="longest reel in seconds (default: 60)")
    p.add_argument("--min-score", type=float, default=0.0,
                   help="skip clips scoring below this (default: 0; lower it to get more clips)")
    p.add_argument("--language", default="auto", choices=["auto", "en", "ru"],
                   help="spoken language; auto picks English or Russian (default: auto)")
    p.add_argument("--model", default="small",
                   help="Whisper model: tiny, base, small, medium, large-v3 (default: small)")
    p.add_argument("--device", default="auto", help="cpu, cuda or auto (default: auto)")
    p.add_argument("--compute-type", default="auto",
                   help="Whisper precision: auto (int8 on CPU, float16 on GPU), int8, float32 ...")
    p.add_argument("--transcript", help="use this transcript JSON instead of transcribing")
    p.add_argument("--font", default="Arial", help="caption font name (default: Arial)")
    p.add_argument("--font-size", type=int, default=96, help="caption size on a 1080x1920 frame (default: 96)")
    p.add_argument("--words", type=int, default=3, help="words per caption line (default: 3)")
    p.add_argument("--upper", action="store_true", help="captions in capital letters")
    p.add_argument("--no-captions", action="store_true", help="don't burn captions in")
    p.add_argument("--no-speakers", action="store_true",
                   help="for split screens: don't switch between the two people")
    p.add_argument("--picker", default="auto", choices=["auto", "gemini", "rules"],
                   help="who picks the moments: gemini (needs GEMINI_API_KEY), rules, or auto "
                        "(gemini when a key is set, else rules; default)")
    p.add_argument("--plan-only", action="store_true", help="pick clips and print them, render nothing")
    p.add_argument("--version", action="version", version=f"reelcut {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    require_ffmpeg()
    if not os.path.isfile(args.video):
        print(f"No such file: {args.video}", file=sys.stderr)
        return 2
    if args.min_len >= args.max_len:
        print("--min must be shorter than --max", file=sys.stderr)
        return 2

    try:
        info = probe(args.video)
    except Exception:  # noqa: BLE001
        print(f"Couldn't read {args.video} as a video. Is the file complete and a real video?",
              file=sys.stderr)
        return 2
    os.makedirs(args.out, exist_ok=True)
    print(f"[reelcut] {os.path.basename(args.video)}: {info.width}x{info.height}, "
          f"{info.duration / 60:.1f} min")

    # 1. Transcript (cached next to the outputs so re-runs are fast).
    cache = os.path.join(args.out, "transcript.json")
    t0 = time.time()
    if args.transcript:
        transcript = load_transcript(args.transcript)
        print(f"[reelcut] using transcript {args.transcript}")
    elif os.path.isfile(cache):
        transcript = load_transcript(cache)
        print(f"[reelcut] using cached transcript {cache} (delete it to transcribe again)")
    else:
        if not info.has_audio:
            print("This video has no audio track to transcribe.", file=sys.stderr)
            return 2
        print(f"[reelcut] transcribing with Whisper '{args.model}' (the model downloads the first time)")
        transcript = transcribe(args.video, language=args.language,
                                model_size=args.model, device=args.device,
                                compute_type=args.compute_type)
        print(f"[reelcut] transcribed in {time.time() - t0:.0f}s")
    transcript.setdefault("duration", info.duration)
    save_transcript(transcript, cache)
    words = transcript["words"]
    print(f"[reelcut] {len(words)} words, language {transcript['language']}")

    # 2. Pick clips that hold a whole thought.
    whole = info.duration <= args.max_len + 1 and bool(words)
    if whole:
        # Already short: one reel of the whole video, nothing cut away.
        print(f"[reelcut] the video is {info.duration:.0f}s, no longer than a reel, so it's kept whole")
        clips = [Clip(0.0, info.duration, 0.0, split_sentences(words),
                      ["whole video: it's no longer than the longest reel"])]
    else:
        clips = []
        use_ai = args.picker == "gemini" or (args.picker == "auto" and os.environ.get("GEMINI_API_KEY", "").strip())
        if use_ai:
            from .ai_picker import AIPickError, pick_clips_ai
            try:
                clips, model = pick_clips_ai(transcript, count=args.clips, min_len=args.min_len,
                                             max_len=args.max_len)
                print(f"[reelcut] Gemini ({model}) picked {len(clips)} moments")
            except AIPickError as e:
                print(f"[reelcut] Gemini couldn't pick ({e}), so the rules pick instead")
        if len(clips) < args.clips:
            rule_clips = pick_clips(transcript, count=args.clips + len(clips), min_len=args.min_len,
                                    max_len=args.max_len, min_score=args.min_score)
            for c in rule_clips:  # fill up with rule picks that don't overlap
                if len(clips) >= args.clips:
                    break
                if all(c.end <= o.start - 1.0 or c.start >= o.end + 1.0 for o in clips):
                    clips.append(c)
            clips.sort(key=lambda c: c.start)
    if not clips and not whole and args.min_len > 5:
        # Short source video (or very choppy speech): relax the limits rather than fail.
        print(f"[reelcut] nothing of {args.min_len:.0f}s or more fits, trying shorter clips")
        clips = pick_clips(transcript, count=args.clips, min_len=5,
                           max_len=args.max_len, min_score=-100)
    if not clips:
        print(f"No stretch of {args.min_len:.0f} to {args.max_len:.0f}s of whole sentences was found. "
              "Try a wider --min/--max range.", file=sys.stderr)
        return 1
    if len(clips) < args.clips and not whole:
        print(f"[reelcut] only {len(clips)} clips scored above {args.min_score} without overlapping "
              "(use --min-score -5 to allow weaker ones)")

    summary = []
    for n, clip in enumerate(clips, 1):
        start, end = (0.0, round(info.duration, 3)) if whole else padded_bounds(clip, words, info.duration)
        name = f"reel_{n:02d}"
        item = {
            "file": f"{name}.mp4",
            "start": start, "end": end, "duration": round(end - start, 2),
            "score": round(clip.score, 2),
            "title": clip.title, "why": clip.reasons, "text": clip.text,
        }
        if clip.hook:
            item["hook"] = clip.hook
        summary.append(item)
        print(f"\n[{n}] {start:.1f}s to {end:.1f}s ({end - start:.0f}s), score {clip.score:.1f}")
        print(f"    \"{clip.title}\"")
        if clip.hook:
            print(f"    hook: {clip.hook}")
        for r in clip.reasons:
            print(f"    {r}")
        if args.plan_only:
            continue

        # 3. Captions, 4. reframe plan, 5. render.
        clip_words = shift_words(words, start, end - start)
        write_srt(clip_words, os.path.join(args.out, f"{name}.srt"))
        ass_name = None
        if not args.no_captions:
            ass_name = f"{name}.ass"
            write_ass(clip_words, os.path.join(args.out, ass_name), end - start,
                      font=args.font, font_size=args.font_size,
                      uppercase=args.upper, max_words=args.words)
        plan = None
        if info.width > info.height and not args.no_speakers:
            try:
                result = plan_speakers(args.video, start, end, info.width, info.height, clip_words)
            except Exception as e:  # noqa: BLE001  never lose a reel over this
                print(f"    speaker detection skipped: {e}")
                result = None
            if result:
                plan = plan_for_speakers(result, info.width, info.height)
                names = ["left", "right"]
                print("    split screen: " + ", ".join(f"{t:.1f}s {names[p]}" for t, p in plan.speakers))
        if plan is None:
            plan = plan_crop(args.video, start, end, info.width, info.height)
        item["crop"] = {"width": plan.crop_w, "height": plan.crop_h, "steps": plan.steps}
        if plan.speakers:
            item["speakers"] = [{"at": t, "panel": ["left", "right"][p]} for t, p in plan.speakers]
        t1 = time.time()
        render_clip(args.video, start, end, plan, ass_name,
                    os.path.join(args.out, f"{name}.mp4"), info.has_audio)
        print(f"    rendered {name}.mp4 in {time.time() - t1:.0f}s "
              f"({len(plan.steps)} framing{'s' if len(plan.steps) != 1 else ''})")

    with open(os.path.join(args.out, "clips.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"\n[reelcut] done: {len(summary)} reels in {os.path.abspath(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
