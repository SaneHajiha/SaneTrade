#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
: "${SANETRADE_REVISION:?Use the exact source commit}"
: "${SANETRADE_DB_PASSWORD_FILE:?Supply the path of a protected development password file}"
[[ "$SANETRADE_REVISION" =~ ^[0-9a-f]{40}$ ]]
compose=(docker compose --project-name sanetrade-core -f compose.yaml -f compose.core.yaml)
case "${1:-}" in
  up)
    "${compose[@]}" build api
    "${compose[@]}" up -d --wait db
    "${compose[@]}" run --rm --no-deps -T --interactive=false \
      api /app/.venv/bin/alembic upgrade head </dev/null
    "${compose[@]}" up -d --no-build --wait
    ;;
  stop)
    "${compose[@]}" stop api db
    ;;
  verify)
    python3 infra/verify_core.py
    ;;
  backup-drill)
    "${compose[@]}" exec -T db sh -s < infra/db_restore_drill.sh
    ;;
  *)
    printf '%s\n' 'Usage: infra/core.sh up|stop|verify|backup-drill' >&2
    exit 2
    ;;
esac
