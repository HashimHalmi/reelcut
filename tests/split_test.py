"""Split-screen speaker test: does the reel follow whoever is speaking?

Builds a 1280x720 video of two faces side by side (NASA's public-domain
astronaut portrait from scikit-image, the right one mirrored and tinted).
Only the speaker's mouth opens and closes. The listener nods (head movement
that must not count as talking), says a short "yeah", and both laugh once.
A matching transcript gives the words.

Expected framing: left 0-12.4 s, right from ~12.4 s, left again from ~26.4 s.
The "yeah" at 6.2 s and the joint laugh at 20 s must not cause a switch.

Run:  python tests/split_test.py [OUT_DIR]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W, H, FPS, DUR = 1280, 720, 25, 30.0
FACE = 560  # face image size in each panel

# (start, end, who) of speech; who = 0 left, 1 right. "laugh" = both mouths, no words.
SPEECH = [
    (0.5, 6.0, 0, "talk"),
    (6.2, 6.6, 1, "yeah"),      # short backchannel from the right: no switch
    (6.8, 12.0, 0, "talk"),
    (12.5, 19.8, 1, "talk"),   # real turn: switch to right
    (20.0, 20.8, 2, "laugh"),  # both laugh: stay
    (21.0, 26.0, 1, "talk"),
    (26.5, 29.5, 0, "talk"),   # back to left
]
NOD = [(6.8, 12.0, 1)]  # right person nods while listening


def face_images():
    from skimage import data
    img = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR)
    left = cv2.resize(img, (FACE, FACE))
    right = cv2.flip(left, 1)
    right = cv2.addWeighted(right, 0.85, np.full_like(right, (40, 10, 0)), 0.15, 0)
    return left, right


def talking(who: int, t: float) -> bool:
    return any(a <= t <= b and (w == who or w == 2) for a, b, w, _ in SPEECH)


def nodding(who: int, t: float) -> bool:
    return any(a <= t <= b and w == who for a, b, w in NOD)


def make_video(path: str) -> None:
    left, right = face_images()
    # Mouth position in the FACE-sized portrait (face box ~ x 0.34-0.53, y 0.13-0.32 of the image).
    mouth_left = (int(0.439 * FACE), int(0.276 * FACE))
    mouth_right = (FACE - mouth_left[0], mouth_left[1])
    proc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-f", "lavfi", "-i", f"sine=f=180:d={DUR}",
         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", path],
        stdin=subprocess.PIPE)
    for i in range(int(DUR * FPS)):
        t = i / FPS
        frame = np.full((H, W, 3), (30, 30, 30), np.uint8)
        for who, (img, mouth, x0) in enumerate(((left, mouth_left, 40), (right, mouth_right, W // 2 + 40))):
            face = img.copy()
            if talking(who, t):
                opening = int(4 + 9 * abs(np.sin(t * 11 + who)))  # mouth opens and closes
                cv2.ellipse(face, mouth, (14, opening), 0, 0, 360, (20, 20, 60), -1)
            dy = int(6 * np.sin(t * 5)) if nodding(who, t) else 0
            y0 = 80 + dy
            frame[y0:y0 + FACE, x0:x0 + FACE] = face[: H - y0, :]
        cv2.line(frame, (W // 2, 0), (W // 2, H), (60, 60, 60), 2)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    proc.wait()


def make_transcript() -> dict:
    words = []
    for a, b, who, kind in SPEECH:
        if kind == "laugh":
            continue
        if kind == "yeah":
            words.append({"word": "Yeah.", "start": a, "end": b})
            continue
        t, n = a, 0
        while t + 0.3 <= b:
            n += 1
            end_of_sentence = n % 7 == 0 or t + 0.65 > b
            words.append({"word": "word" + ("." if end_of_sentence else ""), "start": round(t, 2), "end": round(t + 0.3, 2)})
            t += 0.36
    return {"language": "en", "duration": DUR, "words": words}


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="reelcut_split_")
    os.makedirs(out, exist_ok=True)
    video, tr = os.path.join(out, "split.mp4"), os.path.join(out, "split_transcript.json")
    make_video(video)
    json.dump(make_transcript(), open(tr, "w"))
    sys.path.insert(0, ROOT)
    from reelcut.speakers import plan_speakers
    from reelcut.transcribe import load_transcript

    words = load_transcript(tr)["words"]
    result = plan_speakers(video, 0.0, DUR, W, H, words)
    if not result:
        print("FAILED: split screen not detected")
        sys.exit(1)
    steps = result["steps"]
    print("panels (face x):", [round(p.face_x) for p in result["panels"]])
    print("steps:", steps)
    for ph in result["phrases"]:
        print(f"  {ph.start:5.1f}-{ph.end:5.1f}  panel={ph.panel}  conf={ph.confidence:.2f}  "
              f"{'backchannel' if ph.is_backchannel else ''}")
    expected = [(0.0, 0), (12.4, 1), (26.4, 0)]
    ok = len(steps) == len(expected) and all(
        p == ep and abs(t - et) <= 0.6 for (t, p), (et, ep) in zip(steps, expected))
    # Render the whole thing as one reel too, so the crop can be checked by eye.
    subprocess.run([sys.executable, "-m", "reelcut", video, "--transcript", tr, "-o", os.path.join(out, "reels"),
                    "--min", "25", "--max", "40", "--no-captions"], check=True, cwd=ROOT)
    print("split test", "PASSED" if ok else f"FAILED: expected {expected}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
