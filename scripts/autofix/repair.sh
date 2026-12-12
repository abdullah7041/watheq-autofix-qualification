#!/usr/bin/env bash
# Runs on a read-only-token job. The container never receives GitHub or deployment credentials.
set -euo pipefail
source_dir="$RUNNER_TEMP/candidate"
meta="$RUNNER_TEMP/candidate.git"
git clone -q --no-checkout --separate-git-dir="$meta" "$GITHUB_WORKSPACE" "$source_dir"
git -C "$source_dir" checkout -q --detach "$RELEASE"
# The container sees a source export. Its Git object store and remote stay on the host.
unlink "$source_dir/.git"
if [[ "$ISSUE" == 3263 ]]; then
  [[ "$TRIAL_SHA" == "$RELEASE" && "$GITHUB_SHA" == "$RELEASE" && "$GITHUB_RUN_ATTEMPT" == 1 ]]
  docker build -q -t watheq-repair -f fixture/Model.Dockerfile .
  # Keep the known answer and the qualification harness out of the model input.
  git --git-dir="$meta" --work-tree="$source_dir" rm -q -r -- fixture scripts .github README.md
  git --git-dir="$meta" --work-tree="$source_dir" -c user.name=Fixture -c user.email=fixture@example.test commit -qm 'Isolate provider source'
else
  docker build -q -t watheq-repair -f scripts/autofix/Dockerfile .
fi
mkdir -p "$RUNNER_TEMP/model-home/.codex" "$RUNNER_TEMP/repair"
cat > "$RUNNER_TEMP/model-home/.codex/config.toml" <<'TOML'
model = "openai/gpt-6.2-sol"
model_reasoning_effort = "medium"
model_provider = "openrouter"
web_search = "disabled"
[features]
code_mode = false
code_mode_only = false
image_generation = false
[agents]
enabled = false
[model_providers.openrouter]
name = "OpenRouter"
base_url = "http://model-gateway:8080/api/v1"
env_key = "MODEL_GATEWAY"
wire_api = "responses"
TOML
opts=(--rm --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges --pids-limit 512 --memory 5g
      -v "$source_dir:/work" -w /work -e HOME=/home/repair -v "$RUNNER_TEMP/model-home:/home/repair")
docker run "${opts[@]}" -e PUPPETEER_SKIP_DOWNLOAD=true watheq-repair npm ci --no-audit --no-fund
source scripts/autofix/gateway.sh
location=$(python3 scripts/autofix/incident.py location)
prompt="Investigate Watheq functional incident $ISSUE: signal $SIGNAL, exception type $KIND, release $RELEASE. Application frame: $location.
Use only this source tree and synthetic local fixtures. Never contact a live application or use customer data.
Read CLAUDE.md. Reproduce the reported functional outcome with a new focused Vitest test named autofix-$ISSUE.test.ts or .tsx under src/__tests__ or netlify/functions/__tests__.
Run the test before the fix. If it fails for the reported reason, correct the product code and run it again.
Leave only the new test and minimal production code in src, netlify/functions or netlify/lib. Do not edit existing tests, manifests or monitoring to suppress the failure.
If there is insufficient incident evidence, an upstream outage, or a security incident requiring investigation, leave the source untouched.
Write a single status to /home/repair/result: candidate, upstream, or unreproduced. No fix is released by this job."
if [[ "$ISSUE" == 3263 ]]; then
  prompt+=" This tiny synthetic project has no CLAUDE.md. Investigate netlify/lib/model-registry.js. The retired Flash route returns 404. The successor google/gemini-3.5-flash-lite returns a valid summary. A refusal must be AI_PROVIDER_ERROR before charge. Use only local synthetic callbacks. Work within twelve model calls."
fi
client_status=0
timeout 18m docker run "${opts[@]}" --network "$network" -e ISSUE -e MODEL_GATEWAY=isolated-runner watheq-repair \
  codex exec --skip-git-repo-check --ephemeral --dangerously-bypass-approvals-and-sandbox "$prompt" >/dev/null 2>&1 || client_status=$?
# Only the trusted gateway emits these bounded fields. Never export prompts,
# provider bodies, CLI stderr or model-generated content to Actions logs.
if [[ "$ISSUE" == 3263 ]]; then
  receipt=$(timeout 20s docker exec "$gateway" python3 -B /gateway.py --seal 2>/dev/null) || receipt=
  diagnostics=$(docker logs "$gateway" 2>/dev/null | grep -E '^(gateway=[a-z0-9_]{1,48}|requests=[0-9]+ remaining_microdollars=[0-9]+)$') || diagnostics=gateway=log_unavailable
  printf 'client_exit=%s\n%s\n' "$client_status" "$diagnostics" | tail -15 | tee -a "$GITHUB_STEP_SUMMARY"
  # A prior log entry cannot confirm the cost of a later stream.
  if [[ "$diagnostics" == *gateway=* || ! "$receipt" =~ ^requests=[1-9][0-9]*[[:space:]]remaining_microdollars=[0-9]+$ ]]; then
    echo 'status=unverified' >> "$GITHUB_OUTPUT"
    exit 0
  fi
fi
if [[ "$client_status" != 0 ]]; then
  echo 'status=unverified' >> "$GITHUB_OUTPUT"
  exit 0
fi
result="$RUNNER_TEMP/model-home/result"
if [[ ! -f "$result" || -L "$result" || $(stat -c %s "$result") -gt 32 ]]; then
  echo 'status=unreproduced' >> "$GITHUB_OUTPUT"
  exit 0
fi
case "$(cat "$result")" in
  candidate) python3 scripts/autofix/patch.py collect "$meta" "$source_dir" "$RUNNER_TEMP/repair" ;;
  upstream) echo 'status=upstream' >> "$GITHUB_OUTPUT";;
  *) echo 'status=unreproduced' >> "$GITHUB_OUTPUT";;
esac
