#!/usr/bin/env bash
set -euo pipefail
bundle="$RUNNER_TEMP/repair"
branch="codex/autofix-$ISSUE-$RELEASE-$SIGNAL"
if [[ "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/heads/main" --jq .object.sha)" != "$BASE_SHA" ]]; then
  echo 'status=stale' >> "$GITHUB_OUTPUT"
  exit 0
fi
: "${VERIFY_EVIDENCE:?Missing independent verification evidence}"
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
url=$(gh pr create --draft --base main --head "$branch" --title "Repair $SIGNAL (Sentry $ISSUE)" --body-file "$RUNNER_TEMP/pr-body")
if [[ "$(gh pr view "$url" --json isDraft --jq .isDraft)" != true ]]; then
  echo 'GitHub did not confirm a draft pull request' >&2
  exit 1
fi
echo "url=$url" >> "$GITHUB_OUTPUT"
echo 'status=ready' >> "$GITHUB_OUTPUT"
