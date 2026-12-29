#!/usr/bin/env bash
# Put this run's rendered videos on the "yt-previews" release: a direct link to watch, and where
# pipeline.py fetch gets the file from. Needs GH_TOKEN with contents: write.
set -euo pipefail
shopt -s nullglob
gh release view yt-previews >/dev/null 2>&1 ||
  gh release create yt-previews --prerelease --title "Video previews" --notes "Renders waiting for review. Not releases of this software."
for file in pipeline/*/*/final.mp4; do
  dir=$(dirname "$file")
  name="$(basename "$(dirname "$dir")")--$(basename "$dir").mp4"
  cp "$file" "/tmp/$name"
  gh release upload yt-previews "/tmp/$name" --clobber
  { echo "[Watch](https://github.com/$GITHUB_REPOSITORY/releases/download/yt-previews/$name)"; echo; cat "$dir/preview_report.md"; } | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
done
