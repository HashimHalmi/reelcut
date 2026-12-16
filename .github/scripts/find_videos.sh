#!/usr/bin/env bash
# Writes the videos to process into work/videos.txt and sets the step output "count".
set -euo pipefail
mkdir -p work
: > work/videos.txt
VIDEO_RE='\.(mp4|mov|m4v|mkv|webm|avi)$'

# REELCUT_EVENT lets the test workflow use the manual-run path.
EVENT="${REELCUT_EVENT:-${GITHUB_EVENT_NAME}}"
if [ "$EVENT" = "workflow_dispatch" ]; then
  case "${VIDEO_INPUT}" in
    http://*|https://*)
      name=$(basename "${VIDEO_INPUT%%[?#]*}")
      echo "$name" | grep -qiE "$VIDEO_RE" || name="video.mp4"
      echo "Downloading the video from the link"
      curl -fsSL --retry 3 -o "work/$name" -- "${VIDEO_INPUT}"
      echo "work/$name" >> work/videos.txt
      ;;
    *)
      if [ ! -f "${VIDEO_INPUT}" ]; then
        echo "::error::There is no file called '${VIDEO_INPUT}' in the repository. Use a path like input/my_talk.mp4."
        exit 1
      fi
      echo "${VIDEO_INPUT}" >> work/videos.txt
      ;;
  esac
else
  # Videos added or changed in input/ by this push. Compare the commit before the
  # push with the new one (the event's own file lists are empty for website uploads).
  before="${PUSH_BEFORE:-}"
  if [ -n "$before" ] && ! [[ "$before" =~ ^0+$ ]] && git fetch -q --no-tags --depth=1 origin "$before"; then
    git diff --name-only --diff-filter=AM -z "$before" HEAD -- input/ | tr '\0' '\n' > work/changed.txt
  else
    git ls-files -z -- input/ | tr '\0' '\n' > work/changed.txt   # first push: take everything
  fi
  grep -iE "$VIDEO_RE" work/changed.txt \
    | while IFS= read -r f; do [ -f "$f" ] && echo "$f"; done >> work/videos.txt || true
fi

count=$(grep -c . work/videos.txt || true)
echo "count=$count" >> "$GITHUB_OUTPUT"
if [ "$count" = "0" ]; then
  echo "::notice::No new video in input/, so there is nothing to do."
  exit 0
fi

# Check each file really is a video before the long steps start.
while IFS= read -r f; do
  size=$(du -h "$f" | cut -f1)
  echo "Video: $f ($size)"
  if head -c 512 "$f" | grep -qiE '<html|<!doctype'; then
    echo "::error::'$f' is a web page, not a video. The link must download the video file itself (a direct link)."
    exit 1
  fi
done < work/videos.txt
