#!/usr/bin/env bash
# Move the notifier only after both databases describe the same delivery state.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
mode=${1:---check}
[[ "$mode" == --check || "$mode" == --apply ]] || exit 2
root=/opt/sanetrade-production
: "${SANETRADE_PRODUCTION_DB_NAME:?Specify the active Production database}"
[[ "$SANETRADE_PRODUCTION_DB_NAME" =~ ^[a-z][a-z0-9_]{0,62}$ ]]
preview=sanetrade-preview-notifier-1
production=sanetrade-production-notifier-1
preview_db=sanetrade-preview-db-1
production_db=sanetrade-production-db-1
compose=(docker compose --project-name sanetrade-production -f compose.production.yaml)
overlay=("${compose[@]}" -f compose.production-notifications.yaml)
export SANETRADE_PRODUCTION_PASSWORD_FILE="$root/secrets/postgres"
export SANETRADE_PRODUCTION_AUTH_FILE="$root/secrets/owner.json"
export SANETRADE_PRODUCTION_AUTH_STATE="$root/auth-state"

running() { [[ "$(docker inspect --format '{{.State.Running}}' "$1" 2>/dev/null)" == true ]]; }
probe() {
    docker exec "$1" psql -U sanetrade -d "$2" -v ON_ERROR_STOP=1 -Atc "$3"
}
fingerprint() {
    probe "$1" "$2" "SELECT row_to_json(t)::text FROM $3 t ORDER BY row_to_json(t)::text COLLATE \"C\"" | sha256sum
}
verify_delivery() {
    local table source target pending
    for table in notification_preferences notification_recipient notification_recipient_link \
        notification_recipient_event notification_recipient_publication \
        notification_recipient_incident notification_invitation notification_recipient_cooldown; do
        source=$(fingerprint "$preview_db" sanetrade "$table") || return 1
        target=$(fingerprint "$production_db" "$SANETRADE_PRODUCTION_DB_NAME" "$table") || return 1
        if [[ "$source" != "$target" ]]; then
            printf 'BLOCKED notification snapshot differs: %s\n' "$table" >&2
            return 1
        fi
    done
    pending=$(probe "$preview_db" sanetrade \
        "SELECT count(*) FROM notification_recipient_event WHERE state IN ('queued','sending')")
    if [[ "$pending" != 0 ]]; then
        printf 'BLOCKED notification queue is not empty\n' >&2
        return 1
    fi
    printf 'PASS notification state matches, no pending deliveries\n'
}
copy_cursor() {
    local source="$1" source_db="$2" target="$3" target_db="$4" rows channel offset
    rows=$(probe "$source" "$source_db" 'SELECT channel,next_offset FROM notification_bot_cursor')
    while IFS='|' read -r channel offset; do
        [[ -z "$channel" ]] && continue
        [[ "$channel" =~ ^(bale|telegram)$ && "$offset" =~ ^[0-9]+$ ]]
        probe "$target" "$target_db" "
            INSERT INTO notification_bot_cursor(channel,next_offset) VALUES ('$channel',$offset)
            ON CONFLICT(channel) DO UPDATE SET
                next_offset=GREATEST(notification_bot_cursor.next_offset,EXCLUDED.next_offset)" >/dev/null
    done <<< "$rows"
}
running "$preview"
! running "$production"
test "$(docker exec sanetrade-production-panel-1 printenv SANETRADE_DB_NAME)" = "$SANETRADE_PRODUCTION_DB_NAME"
verify_delivery
if [[ "$mode" == --check ]]; then
    printf 'READ_ONLY_PRECHECK; Preview remains the sole worker\n'
    exit 0
fi

: "${SANETRADE_REVISION:?Specify the tested and accepted image}"
[[ "$SANETRADE_REVISION" =~ ^[a-f0-9]{40}$ ]]
test "$(docker inspect --format '{{.Config.Image}}' sanetrade-production-panel-1)" = "sanetrade-preview:$SANETRADE_REVISION"
export SANETRADE_NOTIFICATION_PRIVATE_DIR
export SANETRADE_NOTIFICATION_HISTORY_DIR
SANETRADE_NOTIFICATION_PRIVATE_DIR=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/notifier"}}{{.Source}}{{end}}{{end}}' "$preview")
SANETRADE_NOTIFICATION_HISTORY_DIR=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/notification-history"}}{{.Source}}{{end}}{{end}}' "$preview")
test -d "$SANETRADE_NOTIFICATION_PRIVATE_DIR"
test -d "$SANETRADE_NOTIFICATION_HISTORY_DIR"
"${overlay[@]}" config --quiet
exec 9>"$root/notification-handoff.lock"
flock -n 9
docker stop --time 45 "$preview" >/dev/null
success=false
rollback() {
    if [[ "$success" == false ]]; then
        "${overlay[@]}" stop notifier || true
        "${compose[@]}" up -d --wait --no-deps --pull never panel || true
        if ! running "$production" && verify_delivery && \
            copy_cursor "$production_db" "$SANETRADE_PRODUCTION_DB_NAME" "$preview_db" sanetrade; then
            docker start "$preview" >/dev/null
        else
            printf 'BLOCKED automatic rollback to avoid replay; reconcile delivery state privately\n' >&2
        fi
    fi
}
trap rollback EXIT
verify_delivery
copy_cursor "$preview_db" sanetrade "$production_db" "$SANETRADE_PRODUCTION_DB_NAME"
"${overlay[@]}" up -d --wait --no-deps --pull never notifier panel
running "$production"
! running "$preview"
success=true
printf 'PRODUCTION_NOTIFIER_ACTIVE; automatic notifications disabled\n'
