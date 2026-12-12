#!/usr/bin/env bash
set -euo pipefail
bundle="$RUNNER_TEMP/repair"
branch="codex/autofix-$ISSUE-$RELEASE-$SIGNAL"
if [[ "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)" != "$BASE_SHA" ]]; then
  echo 'status=stale' >> "$GITHUB_OUTPUT"
  exit 0
fi
: "${VERIFY_EVIDENCE:?Missing independent verification evidence}"
digest=$(sha256sum "$bundle/test.diff" "$bundle/fix.diff" | cut -d' ' -f1 | sha256sum | cut -d' ' -f1)
[[ "$digest" == "${VERIFY_DIGEST:?Missing verified patch digest}" ]] || exit 1
git switch -c "$branch" "$BASE_SHA"
git apply --index "$bundle/test.diff" "$bundle/fix.diff"
git config user.name "Watheq Autofix"
git config user.email "autofix@users.noreply.github.com"
git -c core.hooksPath=/dev/null commit -m "Repair $SIGNAL for Sentry issue $ISSUE"
gh auth setup-git
# A retry may find a branch pushed before PR creation failed. Never replace divergent work.
remote=$(git ls-remote --heads origin "refs/heads/$branch" | cut -f1)
if [[ -n "$remote" ]]; then
  git fetch -q origin "$remote"
  git diff --quiet HEAD "$remote" || exit 1
else
  git push origin "HEAD:refs/heads/$branch"
fi
cat > "$RUNNER_TEMP/pr-body" <<EOF
${INCIDENT_SOURCE:-Production} Sentry issue $ISSUE reported $SIGNAL ($KIND) on release $RELEASE.

$VERIFY_EVIDENCE

[Review the verification run](https://github.com/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID). Draft for human review.
EOF
# A lost create response or failed-job retry can leave an open PR at this exact branch tip.
find_draft() {
  gh api --method GET "repos/$GITHUB_REPOSITORY/pulls" -f state=open -f base=main \
    -f head="${GITHUB_REPOSITORY%/*}:$branch" \
    --jq ".[] | select(.draft and .head.repo.full_name == .base.repo.full_name and .head.sha == \"$tip\") | .html_url"
}
tip=${remote:-$(git rev-parse HEAD)}
url=""
if [[ -n "$remote" ]]; then url=$(find_draft); fi
if [[ -z "$url" ]]; then
  [[ "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)" == "$BASE_SHA" ]] || exit 1
  if ! url=$(gh pr create --draft --base main --head "$branch" --title "Repair $SIGNAL (Sentry $ISSUE)" --body-file "$RUNNER_TEMP/pr-body"); then
    url=$(find_draft)
    [[ -n "$url" ]] || exit 1
  fi
fi
# Creation is acknowledged. Preserve the URL even if the independent draft lookup is unavailable.
echo "url=$url" >> "$GITHUB_OUTPUT"
if [[ "$(gh pr view "$url" --json isDraft --jq .isDraft)" != true ]]; then
  echo 'status=draft_unconfirmed' >> "$GITHUB_OUTPUT"
  echo 'GitHub acknowledged the PR. Check its draft state before review.' >&2
  exit 1
fi
echo 'status=ready' >> "$GITHUB_OUTPUT"
