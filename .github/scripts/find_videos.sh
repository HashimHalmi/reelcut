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
    release:*)
      # Redo the reels of an earlier run: its kept copy of the video and its transcript.
      tag="${VIDEO_INPUT#release:}"
      if ! [[ "$tag" =~ ^reels-[A-Za-z0-9-]+$ ]]; then
        echo "::error::Not a valid earlier run: ${VIDEO_INPUT}"; exit 1
      fi
      title=$(gh api "repos/${GITHUB_REPOSITORY}/releases/tags/$tag" --jq .name)
      name=$(printf '%s' "${title#Reels: }" | tr -c 'A-Za-z0-9_-' '_' | tr -s '_' | sed 's/^_//; s/_$//')
      [ -n "$name" ] || name="video"
      echo "Fetching the video kept by the earlier run $tag ($title)"
      gh release download "$tag" --pattern 'source.*' --dir work/redo
      gh release download "$tag" --pattern 'transcript.json' --dir work/redo || true
      src=$(ls work/redo/source.* 2>/dev/null | head -1)
      if [ -z "$src" ]; then echo "::error::The run $tag kept no copy of its video"; exit 1; fi
      mv "$src" "work/$name.${src##*.}"
      [ -f work/redo/transcript.json ] && mv work/redo/transcript.json "work/$name.transcript.json"
      echo "work/$name.${src##*.}" >> work/videos.txt
      ;;
    branch:*)
      # Uploaded by the website to a temporary branch, possibly in parts.
      spec="${VIDEO_INPUT#branch:}"; branch="${spec%%/*}"; name="${spec#*/}"
      if ! [[ "$branch" =~ ^upload-[A-Za-z0-9-]+$ && "$name" =~ ^[A-Za-z0-9_.-]+$ ]]; then
        echo "::error::Not a valid upload: ${VIDEO_INPUT}"; exit 1
      fi
      echo "Fetching the uploaded video from $branch"
      git fetch -q --no-tags --depth=1 origin "refs/heads/$branch:refs/remotes/origin/$branch"
      : > "work/$name"
      git ls-tree --name-only "origin/$branch" video/ | sort | while IFS= read -r part; do
        case "$part" in "video/$name"|"video/$name".part[0-9][0-9][0-9][0-9])
          git cat-file blob "origin/$branch:$part" >> "work/$name" ;;
        esac
      done
      if [ ! -s "work/$name" ]; then echo "::error::The upload on $branch is empty"; exit 1; fi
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
