# Decisions log

Choices made while building stage 1, so they can be revisited.

| Decision | Why | Revisit when |
|---|---|---|
| Python command-line engine, no website yet | Stage 1 of the plan: prove clip quality before building screens | Clips are good on 10+ real videos |
| Speech to text: faster-whisper, run locally | Free, no account, handles English and Russian with word timings | Speed or accuracy isn't good enough; Deepgram is the paid option in the plan |
| Language: auto-detect, but only ever English or Russian | Kazakh is out of scope; this stops a noisy start being read as a third language | You add a language |
| Default Whisper model `small` | Reasonable accuracy on a laptop CPU | Russian accuracy disappoints: try `medium` |
| Clip picking: explainable rules, every clip snapped to whole sentences | Works with no API key or cost; "keeps the whole thought" is the main complaint about rivals | Stage 1b: AI picker with a Gemini free-tier key you open |
| A reel never opens on a filler ("um", "ну"); weak clips are dropped, not padded | Fewer good reels beat a full set with a bad one | You want a guaranteed count (`--min-score -5`) |
| Default length 20 to 60 seconds, 3 reels | Common short-video lengths | Your audience prefers longer |
| Framing: one steady crop per camera shot, centred on the most-seen face | A jumpy crop looks cheap; per-shot crops can't jitter | Stage 3 quality work: follow whoever is talking |
| Face detection: OpenCV's built-in detector, OpenCV pinned below 5 | No model download; OpenCV 5 removed this detector | Faces are missed in real videos (switch to a small neural detector) |
| Captions: 3 words a line, spoken word highlighted yellow, Arial 96px, lower third | Readable on a phone; Arial exists on Windows and macOS | You pick a brand font and colours (`--font`) |
| Captions held on screen through pauses under 0.6s | Stops flicker between sentences | |
| Sound normalised to -14 LUFS | Even volume across reels | |
| Output 1080x1920, 30 fps, H.264 + AAC | Plays everywhere | |
| Transcript cached in the output folder | Re-running for new picks or caption styles skips the slow step | |
| No licence file | The repo is public, but with no licence nobody may reuse the code; you keep all rights while it may become a paid product | You decide to open-source it |
| Tested with a synthetic video, not a real recording | My cloud computer can't download the Whisper model or sample videos | First real run on your computer |
