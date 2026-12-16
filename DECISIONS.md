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
| Runs on GitHub Actions, free runners, CPU only | You asked to run it on GitHub with no installs; Actions is free for public repositories | Videos get long enough to hit the 6-hour job limit |
| Two triggers: a video pushed into `input/`, or a manual run with a repo path or a direct link | The browser upload limit is 25 MB, so big files go in a release and are passed as a link | |
| Whisper model and pip packages cached between runs | Saves downloading about 500 MB every run | |
| Whisper runs in int8 on CPU | Faster and lighter on GitHub's CPU-only computers | |
| A test run on GitHub with espeak-ng speech in English and Russian | My cloud computer can't download Whisper, but GitHub's can; this is the first real-speech test | |
| Upload page on GitHub Pages (docs/), no server | Free, runs in your browser, uses your own narrow token | |
| Page uploads through the Git API to a temporary `upload-<id>` branch, in 24 MB parts, up to 2 GB | GitHub's release upload server refuses requests from web pages, and one Git blob is capped at 100 MB; the workflow joins the parts and removes the branch afterwards | |
| Every run publishes its reels as a pre-release named after the video | Easier to find than Artifacts, and the page lists them | |
| Browser test on every page change (page-test.yml) | Proves upload, run and results in a real browser against the real API; deletes its own test release | |
| No YouTube links | YouTube's terms forbid downloading without permission, and YouTube often blocks server downloads; the site says so instead of failing | You get permission or use your own files |
| Split screen: follow the speaker from mouth movement, with voice as tie-breaker | The two halves share one sound track, so sound alone can't say who talks; a listener smiling or nodding moves too, so the voice settles unclear lines | Switches on the first word of a turn of 1.5 s or more; short lines over the other person don't switch |
| Redo a run with `release:<tag>` | Reuses the kept video and transcript, so a redo skips uploading and transcribing | |
| Gemini picks moments when a GEMINI_API_KEY secret is set; rules otherwise | Rules can't judge what's interesting (a reply and an outro got picked); Gemini's free tier costs nothing. Only the transcript is sent | Newest stable Flash model, found at run time; the key goes in a header, never in logs |
