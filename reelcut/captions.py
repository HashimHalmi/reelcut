"""Word-by-word captions: an ASS file (burned in by FFmpeg) and a plain SRT.

Words are grouped into short lines (3 words by default), and the word being
spoken is highlighted. Times are relative to the clip start.
"""

from __future__ import annotations

import re

PUNCT_END = re.compile(r"[.!?…,;:]+[\"'»”)]*$")


def _ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def group_words(words: list[dict], max_words: int = 3, max_chars: int = 18,
                pause_break: float = 0.6) -> list[list[dict]]:
    groups: list[list[dict]] = []
    current: list[dict] = []
    for i, w in enumerate(words):
        if current:
            chars = sum(len(x["word"]) + 1 for x in current) + len(w["word"])
            gap = w["start"] - current[-1]["end"]
            if (len(current) >= max_words or chars > max_chars or gap >= pause_break
                    or PUNCT_END.search(current[-1]["word"])):
                groups.append(current)
                current = []
        current.append(w)
    if current:
        groups.append(current)
    return groups


def shift_words(words: list[dict], offset: float, clip_len: float) -> list[dict]:
    out = []
    for w in words:
        s, e = w["start"] - offset, w["end"] - offset
        if e <= 0 or s >= clip_len:
            continue
        out.append({"word": w["word"], "start": max(0.0, s), "end": min(clip_len, e)})
    return out


def write_ass(words: list[dict], path: str, clip_len: float, font: str = "Arial",
              font_size: int = 96, uppercase: bool = False, max_words: int = 3,
              highlight: str = "&H00E5FF&") -> None:
    """highlight is an ASS colour tag value (&HBBGGRR&); default is a warm yellow."""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Reel,{font},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,80,80,520,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    groups = group_words(words, max_words=max_words)
    for g, group in enumerate(groups):
        tokens = [_escape(w["word"].upper() if uppercase else w["word"]) for w in group]
        group_end = group[-1]["end"]
        # Hold the line on screen through short pauses so captions don't flicker.
        next_start = groups[g + 1][0]["start"] if g + 1 < len(groups) else clip_len
        hold_until = min(next_start, group_end + 0.6, clip_len)
        for i, w in enumerate(group):
            start = w["start"]
            end = group[i + 1]["start"] if i + 1 < len(group) else max(group_end, hold_until)
            if end - start < 0.02:
                continue
            text = " ".join(
                f"{{\\c{highlight}}}{tok}{{\\c&HFFFFFF&}}" if j == i else tok
                for j, tok in enumerate(tokens)
            )
            lines.append(
                f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Reel,,0,0,0,,{text}\n"
            )
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def write_srt(words: list[dict], path: str, max_words: int = 7) -> None:
    out = []
    for n, group in enumerate(group_words(words, max_words=max_words, max_chars=42), 1):
        text = " ".join(w["word"] for w in group)
        out.append(f"{n}\n{_srt_time(group[0]['start'])} --> {_srt_time(group[-1]['end'])}\n{text}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
