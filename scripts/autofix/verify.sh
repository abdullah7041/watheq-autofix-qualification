#!/usr/bin/env bash
set -euo pipefail
verifier_dir=$(cd "$(dirname "$0")" && pwd)
bundle="$RUNNER_TEMP/repair"
test_file=$(cat "$bundle/test-path")
IFS='|' read -r group title reason < <(python3 "$verifier_dir/contracts.py")
trusted_path=src/__tests__/trusted-contract.test.ts
case "$group" in
  optimize) trusted_path=netlify/functions/__tests__/autofix-163.test.ts
            trusted="$verifier_dir/../../$trusted_path" ;;
  sandbox) trusted_path=netlify/functions/__tests__/trusted-contract.test.ts
           trusted="$verifier_dir/../../fixture/regression.txt" ;;
  pdf) trusted_path=netlify/lib/__tests__/autofix-pdf.test.ts
       trusted="$verifier_dir/../../$trusted_path" ;;
  local) trusted="$verifier_dir/contracts/$group.txt" ;;
  feed|handoff) trusted="$verifier_dir" ;;
  *) exit 1 ;;
esac
contract_check() {
  local stage="$1" dest="$2"
  local opts=(--rm --network none --user node --cap-drop ALL --security-opt no-new-privileges
    --pids-limit 1024 -v "$bundle:/patch:ro")
  # The proposed regression is never loaded in this container.
  if [[ "$group" == feed || "$group" == handoff ]]; then
    docker run "${opts[@]}" -v "$trusted:/work/scripts/autofix:ro" \
      -e VITE_SUPABASE_URL=https://fixture.supabase.example -e VITE_SUPABASE_ANON_KEY=sb_publishable_fixture \
      -e VITE_JOB_CATALOGUE_ENABLED=true -e AUTOFIX_BROWSER_CONTRACT="$group" watheq-check \
      bash -eu -c 'if [[ "$1" == green ]]; then git apply /patch/fix.diff; fi
        npm run build || exit 1
        exec node scripts/autofix/qualify-browser.mjs' bash "$stage"
  else
    docker run "${opts[@]}" -v "$trusted:/work/$trusted_path:ro" -v "$dest:/evidence" watheq-check \
      bash -eu -c 'if [[ "$1" == green ]]; then git apply /patch/fix.diff; fi
        exec node node_modules/vitest/vitest.mjs run "$2" --reporter=json --outputFile=/evidence/result.json' bash "$stage" "$trusted_path"
  fi
}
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
  local red_status=0
  contract_check red "$red_dir" || red_status=$?
  if [[ "$group" == feed || "$group" == handoff ]]; then
    [[ "$red_status" == 42 ]] || { echo 'Expected browser contract failure absent'; return 1; }
  else
    [[ "$red_status" == 1 ]] || { echo 'Expected trusted assertion failure absent'; return 1; }
  fi
  contract_check green "$green_dir"
  if [[ "$group" != feed && "$group" != handoff ]]; then
    python3 "$verifier_dir/verify_results.py" "$red_dir/result.json" "$green_dir/result.json" "$trusted_path" "$SIGNAL"
  fi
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
digest=$(sha256sum "$bundle/test.diff" "$bundle/fix.diff" | cut -d' ' -f1 | sha256sum | cut -d' ' -f1)
echo "digest=$digest" >> "$GITHUB_OUTPUT"
evidence="Trusted: $title. Expected RED: $reason. GREEN: passed. RED assertion failure then GREEN pass for \`$test_file\` on release \`$RELEASE\`"
if [[ "$RELEASE" != "$BASE_SHA" ]]; then evidence+=" and base \`$BASE_SHA\`"; fi
echo "evidence=$evidence. Base: $BASE_SHA. Patch digest: $digest. Lint, types and repository tests passed on the proposed base." >> "$GITHUB_OUTPUT"
