"""Print a Markdown summary of the reels for the GitHub run page."""

import json
import os
import sys

root = sys.argv[1] if len(sys.argv) > 1 else "reels"
print("## Reels\n")
found = False
for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
    path = os.path.join(root, name, "clips.json")
    if not os.path.isfile(path):
        continue
    found = True
    clips = json.load(open(path, encoding="utf-8"))
    print(f"### {name}\n")
    print("| Reel | From | Length | Score | Opens with |")
    print("|---|---|---|---|---|")
    for c in clips:
        start = f"{int(c['start'] // 60)}:{c['start'] % 60:04.1f}"
        title = c["title"].replace("|", "/")
        print(f"| {c['file']} | {start} | {c['duration']:.0f}s | {c['score']} | {title} |")
    print()
if found:
    print("Download them from **Releases** on the repository's main page, or from **Artifacts** at the bottom of this page.")
else:
    print("No reels were made. Open the **Make reels** step above to see why.")
