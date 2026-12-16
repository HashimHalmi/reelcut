"""Gemini picks the reel moments; the rule-based picker is the backup.

Needs a Gemini API key in the GEMINI_API_KEY environment variable (free from
Google AI Studio). Only the transcript text and its timings are sent, never the
video. Any problem (no key, no network, a refusal, a reply that doesn't fit)
raises AIPickError, and the caller falls back to the rules.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request

from .picker import FILLERS, Clip, Sentence, norm, split_sentences

API = "https://generativelanguage.googleapis.com/v1beta"
SKIP_MODELS = ("lite", "image", "tts", "audio", "live", "embedding", "vision", "learnlm", "gemma", "robotics")


class AIPickError(Exception):
    pass


def _request(path: str, key: str, body: dict | None = None, timeout: float = 120.0) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{API}/{path}", data=data, method="POST" if body is not None else "GET",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            if e.code in (429, 500, 503) and attempt < 2:
                time.sleep(20 * (attempt + 1))  # free tier: wait out the per-minute limit
                continue
            if e.code in (400, 401, 403) and "API key" in detail:
                raise AIPickError("Gemini didn't accept the API key") from None
            raise AIPickError(f"Gemini answered {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < 2:
                time.sleep(5)
                continue
            raise AIPickError(f"couldn't reach Gemini ({e})") from None
    raise AIPickError("Gemini kept refusing")


def _version(name: str) -> tuple:
    nums = re.findall(r"\d+(?:\.\d+)?", name.split("/")[-1])
    return tuple(float(n) for n in nums[:1]) or (0.0,)


def choose_model(key: str) -> str:
    """REELCUT_GEMINI_MODEL if set, else the newest stable Flash model the key can use."""
    if os.environ.get("REELCUT_GEMINI_MODEL"):
        return os.environ["REELCUT_GEMINI_MODEL"].removeprefix("models/")
    found = []
    page = ""
    for _ in range(5):
        data = _request(f"models?pageSize=200{page}", key)
        for m in data.get("models", []):
            name = m.get("name", "")
            if "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            low = name.lower()
            if "flash" not in low or any(s in low for s in SKIP_MODELS):
                continue
            stable = "preview" not in low and "exp" not in low
            found.append((stable, _version(name), "latest" in low, name))
        token = data.get("nextPageToken")
        if not token:
            break
        page = f"&pageToken={token}"
    if not found:
        raise AIPickError("no Gemini Flash model is available to this key")
    found.sort(reverse=True)
    return found[0][3].removeprefix("models/")


def _clock(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def _prompt(sentences: list[Sentence], count: int, min_len: float, max_len: float, lang: str) -> str:
    lines = "\n".join(f"[{i}] {_clock(s.start)}-{_clock(s.end)} {s.text}" for i, s in enumerate(sentences))
    language = {"ru": "Russian", "en": "English"}.get(lang, "the transcript's language")
    return f"""You are an editor cutting short vertical reels (TikTok, Reels, Shorts) out of a long talk.

Below is the transcript, one sentence per line: [index] start-end text.

Pick the {count + 3} best moments, best first. Each moment is a run of whole sentences, from
sentence "first" to sentence "last" (inclusive), lasting {min_len:.0f} to {max_len:.0f} seconds.

A great moment:
- makes sense on its own to someone who never saw the rest; it does not open with a reply
  ("Yes, absolutely", "Exactly", "Good point"), a back-reference ("And that's why", "So this")
  or a filler ("um", "so, yeah")
- hooks in the first 3 seconds: a bold claim, a question, a surprise, a mistake, a strong opinion,
  a story starting, a useful tip
- ends on a finished point or a punchline, not mid-thought
- is NOT the intro, the outro, a sign-off, a sponsor read, a plug for another episode,
  a call to subscribe or housekeeping
Moments must not overlap.

For each moment give:
- first, last: sentence indexes
- title: a short catchy title for the reel, at most 8 words, in {language}
- hook: the opening line as a viewer would read it, at most 12 words, in {language}
- why: one short sentence on why it works, in English

Transcript:
{lines}
"""


SCHEMA = {
    "type": "OBJECT",
    "properties": {"clips": {"type": "ARRAY", "items": {
        "type": "OBJECT",
        "properties": {"first": {"type": "INTEGER"}, "last": {"type": "INTEGER"},
                       "title": {"type": "STRING"}, "hook": {"type": "STRING"}, "why": {"type": "STRING"}},
        "required": ["first", "last", "title", "hook", "why"]}}},
    "required": ["clips"],
}


def _fit(sentences: list[Sentence], first: int, last: int, min_len: float, max_len: float):
    """Nudge the end so the moment fits the length limits; None if it can't."""
    if not (0 <= first <= last < len(sentences)):
        return None
    dur = lambda a, b: sentences[b].end - sentences[a].start  # noqa: E731
    while last > first and dur(first, last) > max_len:
        last -= 1
    while last + 1 < len(sentences) and dur(first, last) < min_len and dur(first, last + 1) <= max_len:
        last += 1
    if not (min_len - 2 <= dur(first, last) <= max_len + 1):
        return None
    return first, last


def parse_clips(reply: dict, sentences: list[Sentence], count: int, min_len: float, max_len: float,
                lang: str) -> list[Clip]:
    fillers = FILLERS.get(lang, FILLERS["en"])
    chosen: list[Clip] = []
    raw = reply.get("clips", []) if isinstance(reply, dict) else []
    for rank, c in enumerate(raw):
        try:
            fit = _fit(sentences, int(c["first"]), int(c["last"]), min_len, max_len)
        except (KeyError, TypeError, ValueError):
            continue
        if fit is None:
            continue
        a, b = fit
        window = sentences[a:b + 1]
        if norm(window[0].words[0]["word"]) in fillers:
            continue
        clip = Clip(window[0].start, window[-1].end, float(len(raw) - rank), window,
                    [f"picked by Gemini: {str(c.get('why', '')).strip()}"])
        clip.label = str(c.get("title", "")).strip()[:80] or None
        clip.hook = str(c.get("hook", "")).strip()[:120] or None
        if all(clip.end <= o.start - 1.0 or clip.start >= o.end + 1.0 for o in chosen):
            chosen.append(clip)
        if len(chosen) == count:
            break
    return sorted(chosen, key=lambda c: c.start)


def pick_clips_ai(transcript: dict, count: int = 3, min_len: float = 20.0, max_len: float = 60.0,
                  key: str | None = None) -> tuple[list[Clip], str]:
    """Clips chosen by Gemini, and the model's name. Raises AIPickError."""
    key = key or os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise AIPickError("no GEMINI_API_KEY is set")
    words = transcript.get("words") or []
    sentences = split_sentences(words)
    if not sentences:
        raise AIPickError("the transcript is empty")
    lang = transcript.get("language", "en")
    model = choose_model(key)
    body = {
        "contents": [{"role": "user", "parts": [{"text": _prompt(sentences, count, min_len, max_len, lang)}]}],
        "generationConfig": {"temperature": 0.4, "responseMimeType": "application/json",
                             "responseSchema": SCHEMA},
    }
    data = _request(f"models/{model}:generateContent", key, body, timeout=300)
    try:
        parts = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        reply = json.loads(text)
    except (KeyError, IndexError, TypeError, json.JSONDecodeError):
        reason = (data.get("promptFeedback") or {}).get("blockReason") or "an answer that isn't JSON"
        raise AIPickError(f"Gemini gave {reason}") from None
    clips = parse_clips(reply, sentences, count, min_len, max_len, lang)
    if not clips:
        raise AIPickError("none of Gemini's moments fit the length limits")
    return clips, model
