#!/usr/bin/env bash
set -euo pipefail

: "${SANETRADE_SOPS_FILE:?Set SANETRADE_SOPS_FILE to the encrypted environment file}"
cd -- "$(dirname -- "$0")/.."
case "${1:-}" in
  serve)
    exec sops --input-type dotenv exec-env "$SANETRADE_SOPS_FILE" \
      'uv run --locked uvicorn services.api.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers'
    ;;
  migrate)
    exec sops --input-type dotenv exec-env "$SANETRADE_SOPS_FILE" \
      'uv run --locked alembic upgrade head'
    ;;
  *)
    printf '%s\n' 'Usage: infra/sops-dev.sh serve|migrate' >&2
    exit 2
    ;;
esac
