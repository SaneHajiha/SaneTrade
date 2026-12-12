#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
root=/opt/sanetrade-production
: "${SANETRADE_REVISION:?Specify the tested release revision}"
[[ "$SANETRADE_REVISION" =~ ^[a-f0-9]{40}$ ]]
export SANETRADE_PRODUCTION_PASSWORD_FILE="$root/secrets/postgres"
export SANETRADE_PRODUCTION_AUTH_FILE="$root/secrets/owner.json"
export SANETRADE_PRODUCTION_AUTH_STATE="$root/auth-state"
test "$(stat -c '%a:%u:%g' "$SANETRADE_PRODUCTION_AUTH_FILE")" = 440:0:10001
test "$(stat -c '%a:%u:%g' "$SANETRADE_PRODUCTION_AUTH_STATE")" = 700:10001:10001
image="sanetrade-preview:$SANETRADE_REVISION"
test "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$SANETRADE_REVISION"
test "$(docker inspect --format '{{.State.Health.Status}}' sanetrade-production-db-1)" = healthy
docker compose --project-name sanetrade-production -f compose.production.yaml up -d --wait --no-deps --pull never panel
curl --silent --show-error --fail --max-time 8 http://127.0.0.1:8002/ready
printf '\nPRODUCTION_PANEL_LOOPBACK_READY\n'
