"""The Gemini picker against a stand-in Gemini server (no key or network needed)."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reelcut import ai_picker  # noqa: E402


def transcript(n_sentences=30, sentence_len=6.0):
    words, t = [], 0.0
    for i in range(n_sentences):
        for k in range(10):
            word = f"w{i}_{k}" + ("." if k == 9 else "")
            words.append({"word": word, "start": round(t, 2), "end": round(t + 0.5, 2)})
            t += sentence_len / 10
        t += 0.3
    return {"language": "en", "words": words}


class FakeGemini(BaseHTTPRequestHandler):
    reply = {}
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        FakeGemini.seen.append(("GET", self.path, self.headers.get("x-goog-api-key")))
        self._send({"models": [
            {"name": "models/gemini-9-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-9-flash-lite", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-10-flash-preview", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-8-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-9-pro", "supportedGenerationMethods": ["generateContent"]},
        ]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGemini.seen.append(("POST", self.path, body))
        self._send({"candidates": [{"content": {"parts": [{"text": json.dumps(FakeGemini.reply)}]}}]})


def with_server(fn):
    server = HTTPServer(("127.0.0.1", 0), FakeGemini)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    old = ai_picker.API
    ai_picker.API = f"http://127.0.0.1:{server.server_port}/v1beta"
    try:
        return fn()
    finally:
        ai_picker.API = old
        server.shutdown()


def test_gemini_picks_and_fits_lengths():
    tr = transcript()
    FakeGemini.seen = []
    FakeGemini.reply = {"clips": [
        {"first": 10, "last": 14, "title": "Stress the second verb", "hook": "Most people stress the wrong word", "why": "clear tip"},
        {"first": 12, "last": 13, "title": "Overlaps the first", "hook": "x", "why": "overlap"},       # dropped
        {"first": 2, "last": 29, "title": "Too long, trimmed", "hook": "y", "why": "long"},           # trimmed to fit
        {"first": 99, "last": 120, "title": "Out of range", "hook": "z", "why": "bad"},              # dropped
        {"first": 20, "last": 20, "title": "Too short, extended", "hook": "q", "why": "short"},      # extended
    ]}
    clips, model = with_server(lambda: ai_picker.pick_clips_ai(tr, count=3, min_len=20, max_len=40, key="k-123"))
    assert model == "gemini-9-flash", model           # newest stable Flash, not lite/preview/pro
    assert [c.label for c in clips] == ["Too long, trimmed", "Stress the second verb", "Too short, extended"], [c.label for c in clips]
    for c in clips:
        assert 18 <= c.duration <= 41, c.duration
    assert clips[1].hook == "Most people stress the wrong word"
    assert clips[1].title == "Stress the second verb"
    # The key goes in a header, never in the address.
    assert all("k-123" not in path for _, path, _ in FakeGemini.seen)
    assert FakeGemini.seen[0][2] == "k-123"
    prompt = FakeGemini.seen[1][2]["contents"][0]["parts"][0]["text"]
    assert "[10]" in prompt and "20 to 40 seconds" in prompt


def test_no_key_falls_back():
    os.environ.pop("GEMINI_API_KEY", None)
    try:
        ai_picker.pick_clips_ai(transcript(), key="")
    except ai_picker.AIPickError as e:
        assert "GEMINI_API_KEY" in str(e)
    else:
        raise AssertionError("expected AIPickError")


def test_unreachable_gemini_raises():
    old = ai_picker.API
    ai_picker.API = "http://127.0.0.1:9/v1beta"
    orig_sleep = ai_picker.time.sleep
    ai_picker.time.sleep = lambda s: None
    try:
        ai_picker.pick_clips_ai(transcript(), key="k")
    except ai_picker.AIPickError as e:
        assert "reach Gemini" in str(e)
    else:
        raise AssertionError("expected AIPickError")
    finally:
        ai_picker.API = old
        ai_picker.time.sleep = orig_sleep
