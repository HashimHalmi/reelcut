#!/usr/bin/env bash
# Publishes the reels as a pre-release tagged reels-<REQUEST_ID>, so the upload page
# can list and link them. Clip details go in the notes as base64 JSON.
set -euo pipefail
if ! [[ "$REQUEST_ID" =~ ^[A-Za-z0-9-]+$ ]]; then
  echo "::error::request_id may only contain letters, digits and dashes"; exit 1
fi
tag="reels-$REQUEST_ID"
# Title: the video's name, so the Releases list says what each set is.
names=$(for d in reels/*/; do basename "$d"; done | paste -sd, - | sed 's/,/, /g')
title="Reels: ${names:-$REQUEST_ID}"
python .github/scripts/summary.py reels > notes.md
python - >> notes.md <<'PY'
import base64, glob, json
clips = []
for path in sorted(glob.glob("reels/*/clips.json")):
    clips += json.load(open(path, encoding="utf-8"))
data = base64.b64encode(json.dumps(clips, ensure_ascii=False).encode()).decode()
print(f"\n<!-- reelcut-clips:{data} -->")
PY
shopt -s nullglob
files=(reels/*/*.mp4 reels/*/*.srt reels/*/clips.json)
# Keep the source video and its transcript too, so reels can be redone later
# without uploading or transcribing again.
mkdir -p keep
while IFS= read -r video; do
  [ -f "$video" ] || continue
  ext="${video##*.}"
  cp "$video" "keep/source.${ext,,}"
  break
done < work/videos.txt
for t in reels/*/transcript.json; do cp "$t" keep/transcript.json; break; done
files+=(keep/*)
if [ ${#files[@]} -eq 0 ]; then echo "::error::No reels to publish"; exit 1; fi
gh release create "$tag" "${files[@]}" --prerelease --target "$GITHUB_SHA" \
  --title "${title:0:120}" --notes-file notes.md
echo "Published ${#files[@]} files as release $tag"
