"""Fast checks that need no video and no Whisper model.

Run:  python -m pytest tests      (or)      python tests/test_engine.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import types
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reelcut import transcribe as tr  # noqa: E402
from reelcut.captions import group_words, write_ass  # noqa: E402
from reelcut.picker import TERMINAL, pick_clips, split_sentences  # noqa: E402
from reelcut.reframe import CropPlan  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_test_video import EN, RU, make_transcript  # noqa: E402


def test_clips_keep_whole_sentences():
    for sentences, lang in ((EN, "en"), (RU, "ru")):
        t = make_transcript(sentences, lang)
        words = t["words"]
        starts = {id(s.words[0]) for s in split_sentences(words)}
        clips = pick_clips(t, count=3, min_len=20, max_len=45)
        assert clips, lang
        for c in clips:
            assert id(c.words[0]) in starts, "clip must start on a sentence start"
            assert TERMINAL.search(c.words[-1]["word"]), "clip must end on a full stop"
            assert 20 <= c.duration <= 45
        for a, b in zip(clips, clips[1:]):
            assert a.end < b.start, "clips must not overlap"


def test_filler_opening_is_not_picked():
    clips = pick_clips(make_transcript(EN, "en"), count=5, min_len=20, max_len=45)
    assert all(not c.text.lower().startswith("um") for c in clips)
    clips = pick_clips(make_transcript(RU, "ru"), count=5, min_len=20, max_len=45)
    assert all(not c.text.lower().startswith("ну") for c in clips)


def test_caption_events_never_overlap():
    words = make_transcript(EN, "en")["words"][:60]
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "c.ass")
        write_ass(words, path, clip_len=60)
        events = []
        for line in open(path, encoding="utf-8"):
            if line.startswith("Dialogue:"):
                parts = line.split(",", 9)
                events.append((parts[1], parts[2]))
    assert len(events) == len(words)

    def secs(s):
        h, m, rest = s.split(":")
        return int(h) * 3600 + int(m) * 60 + float(rest)

    for (s1, e1), (s2, _) in zip(events, events[1:]):
        assert secs(s1) < secs(e1) <= secs(s2) + 1e-6


def test_caption_lines_are_short():
    for g in group_words(make_transcript(RU, "ru")["words"]):
        assert len(g) <= 3


def test_crop_expression_switches_at_cuts():
    plan = CropPlan(608, 1080, [(0.0, 100), (12.5, 900), (30.0, 400)])
    assert plan.x_expression() == "if(lt(t,12.500),100,if(lt(t,30.000),900,400))"
    assert CropPlan(608, 1080, [(0.0, 7)]).x_expression() == "7"


def test_transcribe_with_stand_in_model():
    """Exercises our faster-whisper calls with a fake model of the same shape."""
    Word = types.SimpleNamespace
    calls = {}

    class FakeModel:
        def __init__(self, size, device="auto", compute_type="default"):
            calls["size"] = size

        def detect_language(self, audio, vad_filter=False, language_detection_segments=1):
            # Kazakh scores highest, but only English or Russian may be chosen.
            return "kk", 0.5, [("kk", 0.5), ("ru", 0.3), ("en", 0.1)]

        def transcribe(self, audio, language=None, **kw):
            calls["language"] = language
            calls["word_timestamps"] = kw.get("word_timestamps")
            seg = types.SimpleNamespace(end=2.0, words=[
                Word(word=" Привет,", start=0.1, end=0.5),
                Word(word=" мир.", start=0.6, end=0.9),
                Word(word=" ", start=0.9, end=0.95),
            ])
            return iter([seg]), None

    fake = types.ModuleType("faster_whisper")
    fake.WhisperModel = FakeModel
    saved = sys.modules.get("faster_whisper")
    saved_extract = tr.extract_audio
    sys.modules["faster_whisper"] = fake

    def fake_extract(video, wav_path):  # two seconds of silence, as a real WAV
        with wave.open(wav_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 32000)

    tr.extract_audio = fake_extract
    try:
        out = tr.transcribe("any.mp4", language="auto", model_size="tiny", progress=False)
    finally:
        tr.extract_audio = saved_extract
        if saved is not None:
            sys.modules["faster_whisper"] = saved
        else:
            del sys.modules["faster_whisper"]
    assert out["language"] == "ru" and calls["language"] == "ru"
    assert calls["word_timestamps"] is True
    assert [w["word"] for w in out["words"]] == ["Привет,", "мир."]
    assert out["duration"] == 2.0



def test_read_wav_matches_ffmpeg_output():
    """Our own WAV reader on audio that FFmpeg wrote, as in a real run."""
    import subprocess

    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "a.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                        "sine=f=440:d=1.5:r=48000", "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", path], check=True)
        audio = tr.read_wav(path)
    assert audio.dtype.name == "float32"
    assert abs(len(audio) - 24000) < 50
    assert 0.05 < float(abs(audio).max()) <= 1.0


def test_speaker_switching_rules():
    from reelcut.speakers import Phrase, speaker_steps

    def ph(a, b, panel, text="we talk about this"):
        words = [{"word": w, "start": a, "end": b} for w in text.split()]
        return Phrase(a, b, words, panel, 1.0)

    phrases = [
        ph(0.0, 5.0, 0),
        ph(5.2, 5.6, 1, "yeah"),             # backchannel: ignored
        ph(5.8, 6.5, 1),                     # under 1 s: ignored
        ph(7.0, 9.0, 0),
        ph(9.5, 12.0, 1),                    # real turn: switch
        ph(12.3, 13.0, 0, "mm-hm right"),    # backchannel: ignored
        ph(12.6, 13.4, 0),                   # under 1 s: ignored
        ph(16.0, 19.0, 0),                   # real turn: switch back
        ph(16.5, 18.0, 1),                   # within 1.2 s of that switch: ignored (no flicker)
        ph(19.5, 21.0, None),                # unclear: stay
    ]
    assert speaker_steps(phrases, 25.0) == [(0.0, 0), (9.4, 1), (15.9, 0)]

    # The shot starts on the first word of the new turn ("Exactly, | I know you love it"),
    # and a short line said over the other person, who carries on, changes nothing.
    phrases = [
        ph(0.0, 6.0, 1),
        ph(6.3, 6.9, 0, "exactly"),
        ph(7.0, 10.0, 0),
        ph(10.5, 14.0, 0),
        ph(14.2, 15.3, 1, "i think it is"),  # 1.1 s over the other person: stay
        ph(15.4, 19.0, 0),
    ]
    assert speaker_steps(phrases, 20.0) == [(0.0, 1), (6.2, 0)]


def test_split_long_phrases_at_sentence_ends():
    from reelcut.speakers import Phrase, split_long_phrases

    words = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3}
             for i, w in enumerate("that really hard. Yes, that is more".split())]
    out = split_long_phrases([Phrase(0.0, words[-1]["end"], words)])
    assert [" ".join(w["word"] for w in p.words) for p in out] == ["that really hard.", "Yes, that is more"]

if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {e!r}")
    sys.exit(1 if failed else 0)

