#!/usr/bin/env bash
# Exercise the pinned client with the actual relay. Both containers are offline.
set -euo pipefail
net="fixture-client-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
home=$(mktemp -d)
work=$(mktemp -d)
mkdir -p "$home/.codex"
sed -n '/^model = /,/^TOML$/p' scripts/autofix/repair.sh | sed '$d' > "$home/.codex/config.toml"
grep -Fx 'base_url = "http://model-gateway:8080/api/v1"' "$home/.codex/config.toml"
docker build -q -t watheq-repair -f fixture/Model.Dockerfile fixture
docker network create --internal "$net" >/dev/null
trap 'docker logs "$net" 2>&1 | head -40; docker rm -f "$net" >/dev/null; docker network rm "$net" >/dev/null' EXIT
docker run --rm --network none watheq-repair codex --version
docker run -d --name "$net" --user node --network "$net" --network-alias model-gateway \
  --read-only --cap-drop ALL --security-opt no-new-privileges \
  -e OPENROUTER_API_KEY=synthetic -v "$PWD/scripts/autofix/gateway.py:/gateway.py:ro" \
  -v "$PWD/fixture/offline.py:/offline.py:ro" watheq-repair python3 -Bu /offline.py >/dev/null
timeout 90s docker run --rm --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
  --network "$net" --pids-limit 512 --memory 5g -v "$work:/work" -w /work -e HOME=/home/repair \
  -v "$home:/home/repair" -e MODEL_GATEWAY=isolated-runner watheq-repair \
  codex exec --skip-git-repo-check --ephemeral --dangerously-bypass-approvals-and-sandbox \
  'Check the local tool and return fixture success.' > "$work/reply"
grep -Fx 'fixture success' "$work/reply"
timeout 20s docker exec "$net" python3 -B /gateway.py --seal | grep -Fx 'requests=2 remaining_microdollars=498000'
