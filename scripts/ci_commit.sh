#!/usr/bin/env bash
# Commit pipeline state from a workflow and push it, retrying when another workflow pushed first.
set -euo pipefail
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A pipeline memory scripts/preflight_check.py
if git diff --cached --quiet; then echo "Nothing to commit"; exit 0; fi
git commit -q -m "$1"
for attempt in 1 2 3 4 5; do
  if git pull -q --rebase --autostash origin "$GITHUB_REF_NAME" && git push -q origin "HEAD:$GITHUB_REF_NAME"; then echo "Pushed"; exit 0; fi
  git rebase --abort 2>/dev/null || true
  sleep $((attempt * 5))
done
echo "::error::Could not push pipeline state"; exit 1
