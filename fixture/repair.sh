#!/usr/bin/env bash
set -euo pipefail
case "$ISSUE" in
  3164) echo unreproduced > "$HOME/result"; exit 0 ;;
  3163|3165|3168) ;;
  *) exit 1 ;;
esac
cp fixture/regression.txt "netlify/functions/__tests__/autofix-$ISSUE.test.ts"
if [[ "$ISSUE" == 3168 ]]; then
  echo "import { it, expect } from 'vitest'; import { optimize } from '../../lib/model-registry.js'; it('unrelated', () => expect(optimize.name).toBe('renamed'));" > "netlify/functions/__tests__/autofix-$ISSUE.test.ts"
  sed -i 's/function optimize(/function renamed(/' netlify/lib/model-registry.js
  echo 'export { renamed as optimize };' >> netlify/lib/model-registry.js
elif [[ "$ISSUE" == 3163 ]]; then
  git apply fixture/provider.diff
else
  # A source change that cannot fix either regression. The independent verifier must reject it.
  echo '// Synthetic ineffective candidate' >> netlify/lib/model-registry.js
fi
echo candidate > "$HOME/result"
