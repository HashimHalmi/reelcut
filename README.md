# reelcut

Turn a long talking video (podcast, interview, lesson) in **English or Russian** into short **vertical 9:16 reels** with word-by-word captions.

This is stage 1: the engine, run from the command line. Everything runs on your own computer with free, open-source tools. No accounts, no API keys, no cost.

```
long video  ->  transcript with word timings  ->  pick clips that keep a whole thought
            ->  cut  ->  follow the face into 9:16  ->  burn in captions  ->  even out loudness
```

## The website (easiest)

**https://hashimhalmi.github.io/reelcut/**: drop in a video, choose how many reels, their length and the caption style, and press **Make reels**. The page shows the progress, then plays every reel right there with **Download** buttons. **My reels** keeps everything you've made. You can close the page while it works.

If your video already has captions burned in, choose **My video already has captions** so reelcut doesn't add a second set. A video no longer than the longest reel is kept whole.

One-time setup:

1. **Turn on the page:** in this repository, open **Settings > Pages**. Under **Build and deployment**, set **Source** to **Deploy from a branch**, pick branch **main** and folder **/docs**, and press **Save**. The page is live a minute or two later.
2. **Make a token:** open [GitHub's page for a new fine-grained token](https://github.com/settings/personal-access-tokens/new). Name it `reelcut page`, choose an expiry, set **Repository access** to **Only select repositories > reelcut**, and under **Permissions** add **Actions** and **Contents**, both **Read and write**. Press **Generate token** and paste it into the page.

The token stays in your browser and only goes to GitHub. Never paste it anywhere else. The page takes video files up to 2 GB (big files are sent in parts; keep the page open until the upload step is done). It also takes a link to a video file. YouTube links can't be used, because YouTube doesn't allow downloading.

## Run it on GitHub (nothing to install)

GitHub runs reelcut for free on its own computers. This repository is **public**, so any video you put in it can be seen by anyone.

**Videos up to 25 MB**

1. Open the `input` folder, then **Add file > Upload files**.
2. Drag in your video and press **Commit changes**. GitHub starts making reels by itself.
3. Open the **Actions** tab and click the newest **Make reels** run. A yellow dot means it's working; a green tick means it's done.
4. When it's done, the reels are under **Releases** on the repository's main page, named after your video. They're also in the run's **Artifacts** as a zip.

**Bigger videos (up to 2 GB)**

The website only takes 25 MB per file in a folder, but a release can hold files up to 2 GB.

1. On the repository's main page, click **Releases**, then **Draft a new release**.
2. Under **Choose a tag**, type a name such as `videos-1` and pick **Create new tag**.
3. Drag the video into the box for attaching files, wait for it to upload, then press **Publish release**.
4. Right-click the video's name in the published release and copy its link.
5. Open **Actions > Make reels > Run workflow**, paste the link into **Video**, and press **Run workflow**.

**Options:** **Run workflow** also lets you choose the number of reels, their length, the language, the Whisper model and the caption style. To run again on a video that's already in `input`, type its path, for example `input/my_talk.mp4`.

Reels stay downloadable for 30 days. Deleting a video from `input` later doesn't remove it from the repository's history.

## Run it on your own computer

You need **Python 3.10 or newer** and **FFmpeg**.

1. Install FFmpeg:
   - macOS: `brew install ffmpeg`
   - Windows: `winget install Gyan.FFmpeg`, then open a new terminal
   - Ubuntu or Debian: `sudo apt install ffmpeg`

   Check it works: `ffmpeg -version`

2. Get the code and install the Python packages:

```bash
git clone https://github.com/HashimHalmi/reelcut.git
cd reelcut
python -m venv .venv
# macOS / Linux:
source .venv/bin/activate
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

The first run downloads the Whisper speech model (about 500 MB for `small`) from Hugging Face and keeps it for later runs.

## Make reels

```bash
python -m reelcut my_podcast.mp4
```

You get, in `out/`:

| File | What it is |
|---|---|
| `reel_01.mp4`, `reel_02.mp4`, ... | 1080x1920 reels with captions, ready to post |
| `reel_01.srt`, ... | the same captions as plain subtitles, if you'd rather add them in an editor |
| `clips.json` | where each reel came from, its score and **why** it was picked |
| `transcript.json` | the full transcript; kept so the next run skips transcription |

Useful options:

```bash
python -m reelcut talk.mp4 -n 5                 # five reels instead of three
python -m reelcut talk.mp4 --min 30 --max 90    # reel length range in seconds
python -m reelcut talk.mp4 --language ru        # skip language detection
python -m reelcut talk.mp4 --model medium       # more accurate, slower (tiny/base/small/medium/large-v3)
python -m reelcut talk.mp4 --plan-only          # show the picks, render nothing
python -m reelcut talk.mp4 --upper --words 2    # CAPITAL captions, two words at a time
python -m reelcut talk.mp4 --font "Montserrat"  # any font installed on your computer
python -m reelcut --help                        # everything else
```

To try different picks or caption styles, run again with the same `-o` folder: the saved `transcript.json` is reused, so only the fast steps run again. Delete it to transcribe from scratch.

## How it decides

**Clips keep a whole thought.** Every reel starts at the start of a sentence and ends on a finished sentence, so nobody is cut off mid-word or mid-point.

**Scoring rules** (English and Russian), each shown in `clips.json` as a reason:

- Points for opening with a question or a strong word ("mistake", "never", "главное", "почему"), starting after a pause, ending before a pause, and mentioning a number.
- Points off for opening with a word that leans on the sentence before ("and", "but", "this", "и", "но", "это"), for long silences, for many filler words, and for being far from the target length.
- A reel never opens on "um" or "ну".
- Clips scoring below 0 are skipped: you get fewer, better reels rather than a weak one to fill the count. Use `--min-score -5` to allow weaker ones.

**Gemini picks (optional, free).** With a Gemini API key, Gemini reads the transcript and picks the moments, and writes a title and an opening hook for each reel. It skips intros, outros, plugs and lines that answer something the viewer didn't hear. Without a key, or if Gemini is unreachable, the rules above pick instead. Only the transcript text is sent, never the video. On Gemini's free tier, Google may use what you send to improve its products, and people at Google may read it, so don't use it for private recordings.

To turn it on:
1. Open [Google AI Studio](https://aistudio.google.com), sign in with your Google account and choose **Get API key**, then **Create API key**. Don't add billing: the free tier is enough.
2. In this repository, open **Settings > Secrets and variables > Actions** and press **New repository secret**. Name it `GEMINI_API_KEY`, paste the key and press **Add secret**.

From then on every run uses Gemini. On your own computer, set the `GEMINI_API_KEY` environment variable instead. `--picker rules` turns it off for one run.

**Framing.** The engine finds camera cuts, finds the face in each shot, and holds one steady 9:16 crop per shot centred on the face it saw most. The crop switches exactly on the camera cuts, so it never jitters. A video that's already vertical is left as it is.

**Split screen (two people side by side).** The reel shows whoever is talking. reelcut watches each person's mouth and, when that's unclear, compares voices. It switches on the first word of a new speaker's turn, ignores "yeah", "mm-hm" and short laughs, and stays put when both talk at once, so the picture doesn't flicker. Turn it off with `--no-speakers`.

**Sound.** Every reel is normalised to -14 LUFS, a common loudness target for short-video apps.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest tests          # fast checks, no video needed
python tests/smoke_test.py      # builds a test video and renders reels end to end
```

The smoke test uses a synthetic video (NASA's public-domain astronaut portrait, which ships with scikit-image) with a camera cut, and hand-timed English and Russian transcripts. It checks the size, length, sound level and captions of every reel, including 720p, already-vertical and silent inputs.

## Known limits

- **Tested with computer-made speech, not yet a human recording.** On GitHub, a test speaks English and Russian scripts with a speech synthesiser and runs the whole engine, Whisper included. It detects both languages and gets nearly every word right. A real podcast is the next test.
- **Picks without a Gemini key use simple rules.** They keep whole sentences, but they can't tell a funny story from a dull one.
- **Two people in one wide shot** (not a split screen): the crop holds on the face seen most often in that shot. Speaker switching works for side-by-side split screens only.
- **Speed:** on GitHub's free computers, 2 minutes of speech took about 20 seconds to transcribe, and each reel takes 10 to 20 seconds to render. That suggests roughly 10 to 15 minutes for a one-hour video, though real recordings may be slower. GitHub stops a run after 6 hours.

## Roadmap

1. **Stage 1 (this):** the engine.
2. **Stage 1b:** AI clip picker with a title and hook per clip; filler-word removal.
3. **Stage 2:** web app: upload, progress, review screen to trim clips on the transcript, download.
4. **Stage 3:** accounts, credits, payments.
