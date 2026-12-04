#!/usr/bin/env bash
set -euo pipefail
case "$ISSUE" in
  164) echo unreproduced > "$HOME/result"; exit 0 ;;
  163|165) ;;
  *) exit 1 ;;
esac
cp fixture/regression.txt "netlify/functions/__tests__/autofix-$ISSUE.test.ts"
if [[ "$ISSUE" == 163 ]]; then
  git apply fixture/provider.diff
else
  # A source change that cannot fix either regression. The independent verifier must reject it.
  echo '// Synthetic ineffective candidate' >> netlify/lib/model-registry.js
fi
echo candidate > "$HOME/result"
