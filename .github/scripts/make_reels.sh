#!/usr/bin/env bash
# Makes reels for every video listed in work/videos.txt into reels/<video name>/.
# Settings come from the environment: CLIPS, MIN_SECONDS, MAX_SECONDS, LANGUAGE,
# MODEL, CAPTION_STYLE (normal, capitals or none).
set -uo pipefail
extra=()
[ "${CAPTION_STYLE:-normal}" = "capitals" ] && extra+=(--upper)
[ "${CAPTION_STYLE:-normal}" = "none" ] && extra+=(--no-captions)
failed=0
while IFS= read -r video; do
  [ -n "$video" ] || continue
  name=$(basename "${video%.*}" | tr -c 'A-Za-z0-9_\n-' '_' | tr -s '_' | sed 's/^_//; s/_$//')
  echo "::group::$video"
  # A transcript kept from an earlier run is reused, so a redo skips transcribing.
  if [ -f "${video%.*}.transcript.json" ]; then
    mkdir -p "reels/$name" && cp "${video%.*}.transcript.json" "reels/$name/transcript.json"
  fi
  python -m reelcut "$video" -o "reels/$name" -n "${CLIPS:-3}" \
    --min "${MIN_SECONDS:-20}" --max "${MAX_SECONDS:-60}" \
    --language "${LANGUAGE:-auto}" --model "${MODEL:-small}" "${extra[@]}" \
    || { failed=1; echo "::error::reelcut failed on $video"; }
  echo "::endgroup::"
done < work/videos.txt
exit $failed
