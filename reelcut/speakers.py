"""Follow whoever is speaking in a split-screen video (two people side by side).

How it decides, for one clip:
1. Split screen?  Sample frames; if most have a face in the left half AND a face
   in the right half, treat the video as two panels.
2. Who talks when?  Sample ~12 frames a second. For each panel, measure how much
   the mouth area changes between frames, minus how much the upper face changes
   (so nodding or moving the head doesn't count as talking).
3. Match to speech.  The transcript says when words are spoken. Words are grouped
   into phrases (split at pauses); each phrase goes to the panel whose mouth moved
   more while it was said.
4. Switch rules.  Switch to the other person only when they start a real phrase:
   at least `min_phrase` seconds long and not just "yeah", "mm-hm", "right" or a
   laugh. When it isn't clear (both talking, or nobody moving), stay put.

The result is a list of (time, panel) steps; reframe.py turns it into a crop.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

import cv2
import numpy as np

BACKCHANNEL = {
    "yeah", "yes", "yep", "yup", "mm", "mmm", "mhm", "mm-hm", "mmhmm", "uh-huh", "uh", "um", "hm", "hmm",
    "right", "okay", "ok", "oh", "wow", "nice", "sure", "exactly", "totally", "true", "cool", "ha", "haha",
    "no", "yeah,", "absolutely", "definitely", "great", "good", "aha", "ah",
    # Russian
    "да", "ага", "угу", "ну", "так", "хорошо", "точно", "верно", "конечно", "ой", "ого", "ха",
}
WORD_RE = re.compile(r"[^\w'-]+", re.UNICODE)

_cascade = None


def _faces(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    global _cascade
    if _cascade is None:
        _cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    side = max(24, gray.shape[0] // 10)
    return [tuple(map(int, f)) for f in
            _cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(side, side))]


def _biggest(faces):
    return max(faces, key=lambda f: f[2] * f[3]) if faces else None


@dataclass
class Panel:
    x0: int            # left edge of the panel in the frame
    width: int
    face_x: float = 0  # face centre, frame coordinates (median)
    face_y: float = 0
    face_size: float = 0
    boxes: list = field(default_factory=list)


def _read_samples(video: str, start: float, end: float, fps: float, scale: float):
    """Yields (t_from_clip_start, gray_small_frame)."""
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    step, next_t = 1.0 / fps, start
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if t > end:
            break
        if t + 1e-3 < next_t:
            continue
        next_t = t + step
        small = cv2.resize(frame, None, fx=scale, fy=scale) if scale != 1 else frame
        yield t - start, cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    cap.release()


def detect_panels(video: str, start: float, end: float, width: int, height: int,
                  samples: int = 16) -> list[Panel] | None:
    """Two Panels if the clip is a side-by-side split screen, else None."""
    scale = 360.0 / height if height > 360 else 1.0
    duration = max(end - start, 0.1)
    hits = 0
    left, right = Panel(0, width // 2), Panel(width // 2, width - width // 2)
    for t, gray in _read_samples(video, start, end, samples / duration, scale):
        h, w = gray.shape
        found = []
        for panel, (a, b) in ((left, (0, w // 2)), (right, (w // 2, w))):
            f = _biggest(_faces(cv2.equalizeHist(gray[:, a:b])))
            if f is not None:
                x, y, fw, fh = f
                panel.boxes.append(((x + a) / scale, y / scale, fw / scale, fh / scale))
            found.append(f)
        if all(f is not None for f in found):
            hits += 1
    if hits < max(3, 0.5 * samples) or not left.boxes or not right.boxes:
        return None
    for p in (left, right):
        arr = np.array(p.boxes)
        p.face_x = float(np.median(arr[:, 0] + arr[:, 2] / 2))
        p.face_y = float(np.median(arr[:, 1] + arr[:, 3] / 2))
        p.face_size = float(np.median(arr[:, 2]))
    # Faces of wildly different sizes usually mean it isn't a two-person split.
    big, small = max(left.face_size, right.face_size), min(left.face_size, right.face_size)
    if small < 0.4 * big:
        return None
    return [left, right]


def mouth_activity(video: str, start: float, end: float, panels: list[Panel], height: int,
                   fps: float = 12.0) -> tuple[np.ndarray, np.ndarray]:
    """Times and a (len, 2) array of mouth-movement scores per panel, normalised."""
    scale = 360.0 / height if height > 360 else 1.0
    rois = []
    for p in panels:  # mouth and upper-face boxes in the small frame, from the median face
        s = p.face_size * scale
        cx, cy = p.face_x * scale, p.face_y * scale
        mouth = (int(cx - 0.28 * s), int(cy + 0.18 * s), int(cx + 0.28 * s), int(cy + 0.48 * s))
        upper = (int(cx - 0.35 * s), int(cy - 0.30 * s), int(cx + 0.35 * s), int(cy + 0.02 * s))
        rois.append((mouth, upper))
    times, scores, prev = [], [], None
    for t, gray in _read_samples(video, start, end, fps, scale):
        h, w = gray.shape
        crops = []
        for mouth, upper in rois:
            pair = []
            for (x0, y0, x1, y1), size in ((mouth, (40, 22)), (upper, (40, 22))):
                x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
                patch = gray[y0:y1, x0:x1] if x1 > x0 and y1 > y0 else np.zeros((2, 2), np.uint8)
                pair.append(cv2.resize(patch, size).astype(np.float32))
            crops.append(pair)
        if prev is not None:
            row = []
            for (m, u), (pm, pu) in zip(crops, prev):
                dm = float(np.mean(np.abs(m - pm)))
                du = float(np.mean(np.abs(u - pu)))
                row.append(max(0.0, dm - 0.8 * du))  # mouth moves more than the head did
            times.append(t)
            scores.append(row)
        prev = crops
    if not scores:
        return np.zeros(0), np.zeros((0, 2))
    a = np.array(scores)
    # Normalise each panel: different cameras have different noise and sharpness.
    for k in range(a.shape[1]):
        col = a[:, k]
        base = np.percentile(col, 30)
        spread = np.percentile(col, 90) - base
        a[:, k] = (col - base) / (spread if spread > 1e-6 else 1.0)
    return np.array(times), a


def _norm(word: str) -> str:
    return WORD_RE.sub("", word.lower())


@dataclass
class Phrase:
    start: float
    end: float
    words: list
    panel: int | None = None
    confidence: float = 0.0

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def is_backchannel(self) -> bool:
        return all(_norm(w["word"]) in BACKCHANNEL for w in self.words)


def phrases_from_words(words: list[dict], gap: float = 0.45) -> list[Phrase]:
    out: list[Phrase] = []
    for w in words:
        if out and w["start"] - out[-1].end <= gap:
            out[-1].words.append(w)
            out[-1].end = w["end"]
        else:
            out.append(Phrase(w["start"], w["end"], [w]))
    return out


def _mel_filters(sr: int = 16000, n_fft: int = 512, bands: int = 40,
                 fmin: float = 80.0, fmax: float = 7600.0) -> np.ndarray:
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    inv = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = inv(np.linspace(mel(fmin), mel(fmax), bands + 2))
    bins = np.floor((n_fft + 1) * pts / sr).astype(int)
    fb = np.zeros((bands, n_fft // 2 + 1))
    for i in range(bands):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        fb[i, a:b] = (np.arange(a, b) - a) / max(b - a, 1)
        fb[i, b:c] = (c - np.arange(b, c)) / max(c - b, 1)
    return fb


def voice_features(video: str, start: float, end: float):
    """Times (10 ms steps), cepstra and loudness of the clip's sound, for telling voices apart.
    None if the sound can't be read."""
    try:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", video,
             "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
            capture_output=True, check=True, timeout=600).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    x = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    hop, win = 160, 400
    n = (len(x) - win) // hop
    if n < 50:
        return None
    frames = np.lib.stride_tricks.as_strided(x, (n, win), (x.strides[0] * hop, x.strides[0])) * np.hamming(win)
    logmel = np.log(np.abs(np.fft.rfft(frames, 512)) ** 2 @ _mel_filters().T + 1e-8)
    k = np.arange(40)
    dct = np.cos(np.pi / 40 * (k[:, None] + 0.5) * np.arange(1, 20)[None, :])
    return np.arange(n) * 0.01, logmel @ dct, logmel.mean(axis=1)


def _voice_vector(voice, a: float, b: float):
    t, cep, loud = voice
    m = (t >= a) & (t <= b)
    if m.sum() < 25:
        return None
    keep = loud[m] > np.percentile(loud[m], 40)  # the voiced, louder part
    return cep[m][keep].mean(axis=0)


def label_phrases(phrases: list[Phrase], times: np.ndarray, activity: np.ndarray,
                  voice=None, margin: float = 0.15, sure: float = 0.3) -> None:
    """Gives each phrase the panel of whoever said it.

    Mouths first: the panel whose mouth moved more while the phrase was said. A listener who
    smiles or nods moves too, so the voice breaks ties: phrases the mouths are sure about teach
    what each person sounds like, and every phrase is then also compared with both voices."""
    if len(times) == 0:
        return
    mouth = []
    for ph in phrases:
        mask = (times >= ph.start - 0.1) & (times <= ph.end + 0.1)
        if mask.sum() < 2:
            mouth.append(None)
            continue
        m = activity[mask].mean(axis=0)
        d = float(m[0] - m[1])
        # One mouth still and the other moving counts even when both are small.
        if max(m) > 0.08 and min(m) < 0.2 * max(m):
            d = max(abs(d), sure) * (1 if d > 0 else -1)
        mouth.append(d)

    voice_score = [0.0] * len(phrases)
    if voice is not None:
        vecs = [_voice_vector(voice, p.start, p.end) for p in phrases]
        known = {0: [], 1: []}
        for d, v, p in zip(mouth, vecs, phrases):
            if d is not None and v is not None and abs(d) >= sure and p.duration >= 0.8:
                known[0 if d > 0 else 1].append(v)
        if len(known[0]) >= 2 and len(known[1]) >= 2:
            spread = voice[1].std(axis=0) + 1e-6
            centre = [np.mean(known[k], axis=0) for k in (0, 1)]

            def sounds_left(v):  # > 0 sounds like the left one, < 0 like the right one
                dl = float(np.linalg.norm((v - centre[0]) / spread))
                dr = float(np.linalg.norm((v - centre[1]) / spread))
                return (dr - dl) / (dr + dl + 1e-6)

            # Use the voices only if they really sound different: the phrases the mouths
            # are sure about must mostly sound like their own speaker.
            checks = [sounds_left(v) > 0 for v in known[0]] + [sounds_left(v) < 0 for v in known[1]]
            if sum(checks) >= 0.8 * len(checks):
                for i, v in enumerate(vecs):
                    if v is not None:
                        voice_score[i] = sounds_left(v)

    for ph, d, v in zip(phrases, mouth, voice_score):
        if d is None and v == 0.0:
            continue
        # A clear mouth decides; the voice only settles the unclear ones.
        score = d if d is not None and abs(d) >= sure else (d or 0.0) + v
        if abs(score) >= margin:
            ph.panel = 0 if score > 0 else 1
            ph.confidence = abs(score)


def split_long_phrases(phrases: list[Phrase], max_len: float = 3.0) -> list[Phrase]:
    """Cuts phrases at sentence ends and into pieces of at most ~max_len seconds, so a change of
    speaker without a pause ("...really hard. Yes, that is...") is caught."""
    out = []
    for ph in phrases:
        cur: list = []
        for w in ph.words:
            cur.append(w)
            sentence_end = w["word"].rstrip().endswith((".", "?", "!", "…"))
            if sentence_end or cur[-1]["end"] - cur[0]["start"] >= max_len * 0.6:
                if ph.duration > max_len or sentence_end:
                    out.append(Phrase(cur[0]["start"], cur[-1]["end"], cur))
                    cur = []
        if cur:
            out.append(Phrase(cur[0]["start"], cur[-1]["end"], cur))
    return out


def speaker_steps(phrases: list[Phrase], clip_len: float, min_phrase: float = 1.0,
                  min_hold: float = 1.2, min_turn: float = 1.5) -> list[tuple[float, int]]:
    """(time, panel) steps. Switches only on real phrases from the other panel."""
    confident = [p for p in phrases if p.panel is not None and not p.is_backchannel and p.duration >= min_phrase]
    if not confident:
        confident = [p for p in phrases if p.panel is not None]
    if not confident:
        return []
    current = confident[0].panel
    steps = [(0.0, current)]
    last_switch = 0.0
    for i, p in enumerate(phrases):
        if p.panel is None or p.panel == current:
            continue
        if p.is_backchannel or p.duration < min_phrase:
            continue  # "yeah", "mm-hm", short laughs: stay
        # Start the shot where this person started talking: "No, no, | not at all..." or
        # "Exactly, | I know you guys love it" switch on the first word, not the second phrase.
        j = i
        while (j > 0 and phrases[j - 1].panel == p.panel and phrases[j - 1].confidence >= 0.3
               and phrases[j].start - phrases[j - 1].end < 1.0
               and phrases[j - 1].start - 0.1 - last_switch >= min_hold):
            j -= 1
        # A short line said over the other person, who then carries on, is talking at once:
        # stay on whoever was showing.
        k = i
        while k + 1 < len(phrases) and phrases[k + 1].panel in (None, p.panel):
            k += 1
        turn_end = phrases[k].end if k + 1 < len(phrases) else clip_len
        if turn_end - phrases[j].start < min_turn:
            continue
        t = max(0.0, phrases[j].start - 0.1)
        if t - last_switch < min_hold:
            continue  # no flicker
        current = p.panel
        steps.append((round(t, 3), current))
        last_switch = t
    # Merge steps that ended up identical.
    merged = [steps[0]]
    for t, panel in steps[1:]:
        if panel != merged[-1][1] and t < clip_len:
            merged.append((t, panel))
    return merged


def plan_speakers(video: str, start: float, end: float, width: int, height: int,
                  words: list[dict]) -> dict | None:
    """For a split-screen clip: panels, steps and the reasoning, else None.

    words: transcript words with times relative to the clip start.
    """
    panels = detect_panels(video, start, end, width, height)
    if not panels:
        return None
    times, activity = mouth_activity(video, start, end, panels, height)
    phrases = split_long_phrases(phrases_from_words(words))
    label_phrases(phrases, times, activity, voice_features(video, start, end))
    steps = speaker_steps(phrases, end - start)
    if not steps:
        return None
    return {"panels": panels, "steps": steps, "phrases": phrases}
