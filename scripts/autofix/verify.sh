#!/usr/bin/env bash
set -euo pipefail
verifier_dir=$(cd "$(dirname "$0")" && pwd)
bundle="$RUNNER_TEMP/repair"
test_file=$(cat "$bundle/test-path")
# Each check gets its own writable filesystem from the trusted release image.
# A red test cannot edit the green test's source, dependencies, or evidence.
check() {
  local stage="$1" evidence_dir="$2"
  shift 2
  local volumes=()
  if [[ -n "$evidence_dir" ]]; then volumes=(-v "$evidence_dir:/evidence"); fi
  docker run --rm --network none --user node --cap-drop ALL --security-opt no-new-privileges \
    --pids-limit 1024 -v "$bundle:/patch:ro" "${volumes[@]}" watheq-check \
    bash -eu -c 'git apply /patch/test.diff; if [[ "$1" == green ]]; then git apply /patch/fix.diff; fi; shift; exec "$@"' bash "$stage" "$@"
}
verify_revision() {
  local work red_dir green_dir
  red_dir=$(mktemp -d)
  green_dir=$(mktemp -d)
  chmod 777 "$red_dir" "$green_dir" # Separate writable reports from unprivileged containers.
  work=$(mktemp -d)
  git archive "$1" | tar -x -C "$work"
  docker build -q -t watheq-check -f - "$work" <<'DOCKER'
FROM node:22-bookworm
WORKDIR /work
RUN chown node:node /work
USER node
ENV PUPPETEER_SKIP_DOWNLOAD=true
COPY --chown=node:node . .
RUN npm ci --no-audit --no-fund
DOCKER
  if check red "$red_dir" node node_modules/vitest/vitest.mjs run "$test_file" --reporter=json --outputFile=/evidence/red.json; then
    echo "Regression already passes on $1" >&2
    return 1
  fi
  check green "$green_dir" node node_modules/vitest/vitest.mjs run "$test_file" --reporter=json --outputFile=/evidence/green.json
  python3 "$verifier_dir/verify_results.py" "$red_dir/red.json" "$green_dir/green.json" "$test_file"
}
verify_revision "$RELEASE"
if [[ "$RELEASE" != "$BASE_SHA" ]]; then verify_revision "$BASE_SHA"; fi
check green "" npm run lint
check green "" npm run type:check
check green "" npm run test

# Emit only trusted stage results after every gate passes. Keep candidate text out of the PR body.
evidence="RED assertion failure then GREEN pass for \`$test_file\` on release \`$RELEASE\`"
if [[ "$RELEASE" != "$BASE_SHA" ]]; then evidence+=" and base \`$BASE_SHA\`"; fi
echo "evidence=$evidence. Lint, types and repository tests passed on the proposed base." >> "$GITHUB_OUTPUT"
