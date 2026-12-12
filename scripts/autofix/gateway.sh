# Shared only by the isolated model runner and its credential-free qualification.
network="watheq-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
gateway="$network-gateway"
trap 'docker rm -f "$gateway" >/dev/null 2>&1 || true; docker network rm "$network" >/dev/null 2>&1 || true' EXIT
docker network create --internal "$network" >/dev/null
docker run -d --name "$gateway" --user node --cap-drop ALL --security-opt no-new-privileges --read-only \
  -v "$GITHUB_WORKSPACE/scripts/autofix/gateway.py:/gateway.py:ro" -e OPENROUTER_API_KEY \
  node:22-bookworm python3 -B /gateway.py >/dev/null
docker network connect --alias model-gateway "$network" "$gateway"
