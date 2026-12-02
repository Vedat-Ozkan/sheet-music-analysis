#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
commit=${1:-HEAD}
sha=$(git rev-parse "$commit")
not_logs=(-- . ':!docs/engineering-log.md' ':!CHANGELOG.md')
ask() {
  gh "$@" || { echo "cannot ask GitHub: gh $*" >&2; exit 2; }
}
same_files() {
  git cat-file -e "$1^{commit}" 2>/dev/null || git fetch -q origin "$1" 2>/dev/null || return 1
  git diff --quiet "$1" "$sha" "${not_logs[@]}"
}
repo=$(ask repo view --json nameWithOwner --jq .nameWithOwner)
candidates=()
for earlier in $(git rev-list --first-parent --max-count=50 "$sha"); do
  same_files "$earlier" || break
  candidates+=("$earlier" $(ask api "repos/$repo/commits/$earlier/pulls" --jq '.[].head.sha'))
done
for candidate in "${candidates[@]}"; do
  runs=$(ask run list --workflow tests --commit "$candidate" --status success --json databaseId,headSha --jq '.[] | "\(.databaseId) \(.headSha)"')
  while read -r run head; do
    [ -n "$run" ] || continue
    same_files "$head" || continue
    [ "$(ask run view "$run" --json jobs --jq '[.jobs[] | select(.name | startswith("groups ("))] | length == 4 and all(.conclusion == "success")')" = true ] || continue
    echo "$head"
    exit 0
  done <<< "$runs"
done
exit 1
