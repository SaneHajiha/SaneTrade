#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
case "${1:-}" in
  up)
    : "${SANETRADE_DB_PASSWORD_FILE:?Supply the path of a protected dev password file}"
    docker compose up -d --wait db
    uv run --locked alembic upgrade head
    ;;
  stop)
    docker compose stop db
    ;;
  setup)
    uv sync --locked
    npm --prefix apps/web ci
    npm --prefix apps/web run build
    ;;
  *)
    printf '%s\n' 'Usage: infra/dev.sh setup|up|stop' >&2
    exit 2
    ;;
esac
