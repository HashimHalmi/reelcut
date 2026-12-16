"""Pick clips that keep a whole thought.

Every clip starts at the start of a sentence and ends at the end of one, so a
clip never cuts someone off mid-sentence. Candidates are scored with simple,
explainable rules (English and Russian), and each pick carries its reasons.

This is the free, local picker. A language-model picker (stage 1b, needs an
API key) can replace `score_window` later without touching the rest.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TERMINAL = re.compile(r"[.!?…]+[\"'»”)]*$")
QUESTION = re.compile(r"\?[\"'»”)]*$")
WORD_CHARS = re.compile(r"[^\w'-]+", re.UNICODE)

# Words that usually mean "this sentence depends on the one before it".
CONNECTORS = {
    "en": {"and", "but", "or", "because", "also", "then", "which", "although",
           "though", "plus", "anyway", "otherwise", "therefore", "hence", "besides"},
    "ru": {"и", "но", "а", "или", "потому", "поэтому", "также", "тоже", "зато",
           "однако", "причём", "причем", "который", "которая", "которые", "ведь"},
}
# Openers that point back at something said earlier.
BACK_REFERENCES = {
    "en": {"this", "that", "these", "those", "it", "he", "she", "they", "them",
           "there", "it's", "that's", "he's", "she's", "they're"},
    "ru": {"это", "этот", "эта", "эти", "он", "она", "они", "оно", "его", "её",
           "ее", "их", "там", "тот", "та", "те"},
}
FILLERS = {
    "en": {"um", "uh", "erm", "hmm", "uhm", "mm"},
    "ru": {"ну", "эм", "э", "ээ", "мм", "типа", "короче", "вот"},
}
# Words that often mark a strong, quotable point.
HOOK_WORDS = {
    "en": {"secret", "mistake", "mistakes", "never", "always", "most", "best",
           "worst", "important", "key", "truth", "wrong", "biggest", "nobody",
           "everyone", "why", "how", "lesson", "problem", "simple", "actually"},
    "ru": {"секрет", "ошибка", "ошибки", "никогда", "всегда", "самый", "самое",
           "лучший", "худший", "важно", "главное", "правда", "неправильно",
           "никто", "все", "почему", "как", "урок", "проблема", "просто"},
}
NUMBER = re.compile(r"\d")


def norm(word: str) -> str:
    return WORD_CHARS.sub("", word.lower())


@dataclass
class Sentence:
    words: list[dict]

    @property
    def start(self) -> float:
        return self.words[0]["start"]

    @property
    def end(self) -> float:
        return self.words[-1]["end"]

    @property
    def text(self) -> str:
        return " ".join(w["word"] for w in self.words)


@dataclass
class Clip:
    start: float
    end: float
    score: float
    sentences: list[Sentence]
    reasons: list[str] = field(default_factory=list)
    label: str | None = None   # a title written by the AI picker
    hook: str | None = None    # the AI picker's opening line

    @property
    def duration(self) -> float:
        return self.end - self.start

    @property
    def words(self) -> list[dict]:
        return [w for s in self.sentences for w in s.words]

    @property
    def text(self) -> str:
        return " ".join(s.text for s in self.sentences)

    @property
    def title(self) -> str:
        if self.label:
            return self.label
        first = self.sentences[0].text
        return first if len(first) <= 80 else first[:77].rstrip() + "..."


def split_sentences(words: list[dict], pause_break: float = 1.2, max_len: float = 30.0) -> list[Sentence]:
    """Split on sentence punctuation; also on long pauses or very long run-ons."""
    sentences: list[Sentence] = []
    current: list[dict] = []
    for i, w in enumerate(words):
        current.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt["start"] - w["end"]) if nxt else 0.0
        too_long = current[-1]["end"] - current[0]["start"] > max_len
        if nxt is None or TERMINAL.search(w["word"]) or gap >= pause_break or too_long:
            sentences.append(Sentence(current))
            current = []
    return sentences


def score_window(sents: list[Sentence], prev: Sentence | None, nxt: Sentence | None,
                 lang: str, target: float) -> tuple[float, list[str]]:
    lang = lang if lang in CONNECTORS else "en"
    words = [w for s in sents for w in s.words]
    first_words = [norm(w["word"]) for w in sents[0].words[:2]]
    opener = first_words[0] if first_words else ""
    duration = sents[-1].end - sents[0].start
    score = 0.0
    reasons: list[str] = []

    # 1. Does it stand on its own?
    if opener in CONNECTORS[lang]:
        score -= 3.0
        reasons.append(f"-3 opens with '{opener}', likely needs the sentence before")
    if opener in BACK_REFERENCES[lang]:
        score -= 1.5
        reasons.append(f"-1.5 opens with '{opener}', may point back to earlier talk")
    if not TERMINAL.search(sents[-1].words[-1]["word"]):
        score -= 2.0
        reasons.append("-2 last sentence has no final punctuation")
    else:
        score += 1.0
        reasons.append("+1 ends on a finished sentence")

    # 2. Natural edges: a pause before and after means a topic boundary.
    gap_before = sents[0].start - prev.end if prev else 2.0
    gap_after = nxt.start - sents[-1].end if nxt else 2.0
    if gap_before >= 0.6:
        score += 1.0
        reasons.append(f"+1 starts after a {gap_before:.1f}s pause")
    if gap_after >= 0.6:
        score += 1.0
        reasons.append(f"+1 ends before a {gap_after:.1f}s pause")
    if nxt is not None and norm(nxt.words[0]["word"]) in CONNECTORS[lang]:
        score -= 1.0
        reasons.append("-1 next sentence continues the thought")

    # 3. A hook in the first sentence.
    first = sents[0]
    if QUESTION.search(first.words[-1]["word"]):
        score += 1.5
        reasons.append("+1.5 opens with a question")
    elif len(first.words) <= 12:
        score += 0.5
        reasons.append("+0.5 short opening line")
    hooks = {norm(w["word"]) for w in first.words} & HOOK_WORDS[lang]
    if hooks:
        score += 1.0
        reasons.append(f"+1 strong word up front ({', '.join(sorted(hooks))})")
    if any(NUMBER.search(w["word"]) for w in words):
        score += 0.5
        reasons.append("+0.5 mentions a number")

    # 4. Delivery: steady talking, few fillers, few dead gaps.
    speech = sum(w["end"] - w["start"] for w in words)
    density = speech / duration if duration else 0
    if density < 0.55:
        score -= 2.0
        reasons.append(f"-2 lots of silence ({density:.0%} speech)")
    fillers = sum(1 for w in words if norm(w["word"]) in FILLERS[lang])
    filler_rate = fillers / max(len(words), 1)
    if filler_rate > 0.04:
        score -= 1.5
        reasons.append(f"-1.5 many filler words ({fillers})")
    longest_gap = max((b["start"] - a["end"] for a, b in zip(words, words[1:])), default=0)
    if longest_gap > 2.0:
        score -= 1.0
        reasons.append(f"-1 has a {longest_gap:.1f}s silence inside")

    # 5. Length close to the target.
    off = abs(duration - target) / target
    score -= off * 2.0
    return score, reasons


def pick_clips(transcript: dict, count: int = 3, min_len: float = 20.0,
               max_len: float = 60.0, target: float | None = None,
               min_score: float = 0.0) -> list[Clip]:
    """Best non-overlapping clips. Clips scoring under min_score are dropped:
    fewer good reels beat a full set with a weak one."""
    words = transcript["words"]
    if not words:
        return []
    lang = transcript.get("language", "en")
    target = target or (min_len + max_len) / 2
    sentences = split_sentences(words)

    candidates: list[Clip] = []
    for i in range(len(sentences)):
        for j in range(i, len(sentences)):
            duration = sentences[j].end - sentences[i].start
            if duration > max_len:
                break
            if duration < min_len:
                continue
            window = sentences[i:j + 1]
            if norm(window[0].words[0]["word"]) in FILLERS.get(lang, FILLERS["en"]):
                break  # a reel never opens on "um" / "ну"
            prev = sentences[i - 1] if i > 0 else None
            nxt = sentences[j + 1] if j + 1 < len(sentences) else None
            score, reasons = score_window(window, prev, nxt, lang, target)
            candidates.append(Clip(window[0].start, window[-1].end, score, window, reasons))

    candidates.sort(key=lambda c: c.score, reverse=True)
    chosen: list[Clip] = []
    for cand in candidates:
        if cand.score < min_score:
            break
        if all(cand.end <= c.start - 1.0 or cand.start >= c.end + 1.0 for c in chosen):
            chosen.append(cand)
        if len(chosen) == count:
            break
    return sorted(chosen, key=lambda c: c.start)


def padded_bounds(clip: Clip, words: list[dict], duration: float,
                  lead: float = 0.15, tail: float = 0.4) -> tuple[float, float]:
    """Add a little air around the speech without catching the next word."""
    first_idx = next(i for i, w in enumerate(words) if w is clip.words[0])
    last_idx = next(i for i, w in enumerate(words) if w is clip.words[-1])
    prev_end = words[first_idx - 1]["end"] if first_idx > 0 else 0.0
    next_start = words[last_idx + 1]["start"] if last_idx + 1 < len(words) else duration
    start = max(prev_end + 0.05, clip.start - lead, 0.0)
    end = min(next_start - 0.05, clip.end + tail, duration)
    return round(min(start, clip.start), 3), round(max(end, clip.end), 3)
