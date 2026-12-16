"""Speech to text with word timings, using faster-whisper locally (free, no account).

The transcript is saved as JSON so later runs can skip this slow step:

{
  "language": "en",
  "duration": 812.4,
  "words": [{"word": "Hello", "start": 0.52, "end": 0.81}, ...]
}
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import wave

import numpy as np

SUPPORTED_LANGUAGES = ("en", "ru")


def extract_audio(video_path: str, wav_path: str) -> None:
    """16 kHz mono WAV, which is what Whisper expects."""
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", video_path,
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path,
        ],
        check=True,
    )


def read_wav(path: str) -> np.ndarray:
    """16-bit PCM WAV to float32 samples in [-1, 1].

    We read the file ourselves rather than with faster_whisper.decode_audio,
    which breaks with PyAV 19 ("unexpected keyword argument 'metadata_errors'").
    """
    with wave.open(path, "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError("expected 16-bit mono WAV")
        frames = w.readframes(w.getnframes())
    return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0


def transcribe(
    video_path: str,
    language: str = "auto",
    model_size: str = "small",
    device: str = "auto",
    compute_type: str = "auto",
    progress: bool = True,
) -> dict:
    """Transcribe English or Russian speech with word-level timestamps.

    language: "auto" (choose between English and Russian), "en" or "ru".
    model_size: tiny, base, small, medium, large-v3 (bigger = slower, more accurate).
    compute_type: "auto" uses int8 on a CPU (fast, small) and float16 on a GPU.
    """
    from faster_whisper import WhisperModel

    if language not in ("auto",) + SUPPORTED_LANGUAGES:
        raise ValueError(f"language must be auto, en or ru (got {language!r})")

    with tempfile.TemporaryDirectory() as tmp:
        wav = os.path.join(tmp, "audio.wav")
        extract_audio(video_path, wav)
        audio = read_wav(wav)

    duration = len(audio) / 16000.0
    if compute_type == "auto":
        compute_type = "float16" if _has_cuda() and device in ("auto", "cuda") else "int8"
    model = WhisperModel(model_size, device=device, compute_type=compute_type)

    if language == "auto":
        # Detect on a few 30-second windows, then keep only English vs Russian,
        # so a noisy start can't send us off into a third language.
        _, _, all_probs = model.detect_language(
            audio, vad_filter=True, language_detection_segments=3
        )
        probs = dict(all_probs)
        language = max(SUPPORTED_LANGUAGES, key=lambda code: probs.get(code, 0.0))
        if progress:
            print(
                f"[transcribe] language: {language} "
                f"(en {probs.get('en', 0):.2f}, ru {probs.get('ru', 0):.2f})"
            )

    segments, _info = model.transcribe(
        audio,
        language=language,
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
        condition_on_previous_text=False,
    )

    words = []
    last_report = 0.0
    for seg in segments:
        for w in seg.words or []:
            text = w.word.strip()
            if not text:
                continue
            words.append({"word": text, "start": round(w.start, 3), "end": round(w.end, 3)})
        if progress and seg.end - last_report >= 60:
            last_report = seg.end
            print(f"[transcribe] {seg.end / 60:.1f} of {duration / 60:.1f} min")

    return {"language": language, "duration": round(duration, 3), "words": words}


def _has_cuda() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001
        return False


def load_transcript(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if "words" not in data or not isinstance(data["words"], list):
        raise ValueError(f"{path} is not a reelcut transcript (missing 'words')")
    for w in data["words"]:
        if not {"word", "start", "end"} <= set(w):
            raise ValueError(f"{path}: every word needs word, start and end")
    data.setdefault("language", "en")
    return data


def save_transcript(data: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
