#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
: "${SANETRADE_REVISION:?Supply the exact checked-out Preview commit}"
: "${SANETRADE_PREVIEW_PASSWORD_FILE:?Supply the protected Preview DB credential file}"
[[ "$SANETRADE_REVISION" =~ ^[a-f0-9]{40}$ ]]

compose=(docker compose --project-name sanetrade-preview -f compose.preview.yaml)
if [[ "${SANETRADE_PREVIEW_ENABLE_AUTH:-0}" == 1 ]]; then
  compose+=(-f compose.preview-auth.yaml)
fi
if [[ "${SANETRADE_PREVIEW_ENABLE_WORKER:-0}" == 1 ]]; then
  compose+=(-f compose.preview-worker.yaml)
fi
if [[ -n "${SANETRADE_PREVIEW_RESEARCH_CHARTS:-}" ]]; then
  [[ "${SANETRADE_PREVIEW_ENABLE_AUTH:-0}" == 1 ]]
  compose+=(-f compose.preview-charts.yaml)
  if [[ "${SANETRADE_PREVIEW_ENABLE_WORKER:-0}" == 1 ]]; then
    compose+=(-f compose.preview-worker-charts.yaml)
  fi
fi
if [[ "${SANETRADE_PREVIEW_ENABLE_NOTIFICATIONS:-0}" == 1 ]]; then
  [[ "${SANETRADE_PREVIEW_ENABLE_AUTH:-0}" == 1 ]]
  compose+=(-f compose.preview-notifications.yaml)
fi

case "${1:-}" in
  up)
    "${compose[@]}" build panel
    "${compose[@]}" up -d --wait db
    "${compose[@]}" run --rm --no-deps -T --interactive=false \
      panel /app/.venv/bin/alembic upgrade head </dev/null
    "${compose[@]}" up -d --no-build --wait panel
    if [[ "${SANETRADE_PREVIEW_ENABLE_WORKER:-0}" == 1 ]]; then
      "${compose[@]}" up -d --no-build researcher
    fi
    if [[ "${SANETRADE_PREVIEW_ENABLE_NOTIFICATIONS:-0}" == 1 ]]; then
      "${compose[@]}" up -d --no-build notifier
    elif [[ "$(docker ps -q --filter name='^/sanetrade-preview-notifier-1$')" ]]; then
      docker stop sanetrade-preview-notifier-1
    fi
    ;;
  verify)
    for path in health ready v1/capture-status; do
      curl -fsS "http://127.0.0.1:8001/$path"
      printf '\n'
    done
    ;;
  stop)
    "${compose[@]}" stop
    ;;
  *)
    printf 'Usage: %s up|verify|stop\n' "$0" >&2
    exit 2
    ;;
esac
