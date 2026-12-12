#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "$0")/.."
: "${SANETRADE_REVISION:?Specify the tested Preview revision}"
[[ "$SANETRADE_REVISION" =~ ^[a-f0-9]{40}$ ]]

root=/opt/sanetrade-production
umask 077
install -d -m 0700 "$root" "$root/backup" "$root/secrets"
export SANETRADE_PRODUCTION_PASSWORD_FILE="$root/secrets/postgres"
export SANETRADE_PRODUCTION_AUTH_FILE="$root/secrets/owner.json"
export SANETRADE_PRODUCTION_AUTH_STATE="$root/auth-state"
if [[ ! -s "$SANETRADE_PRODUCTION_PASSWORD_FILE" ]]; then
    openssl rand -hex 32 > "$SANETRADE_PRODUCTION_PASSWORD_FILE"
fi
chgrp 10001 "$SANETRADE_PRODUCTION_PASSWORD_FILE"
chmod 0440 "$SANETRADE_PRODUCTION_PASSWORD_FILE"
compose=(docker compose --project-name sanetrade-production -f compose.production.yaml)
"${compose[@]}" config --quiet
"${compose[@]}" up -d --wait db
target() { "${compose[@]}" exec -T db "$@"; }
schema_exists=$(target psql -U sanetrade -d sanetrade -Atqc "select to_regclass('public.alembic_version') is not null")
if [[ "$schema_exists" != f ]]; then
    printf 'Production DB already contains a restored schema. Existing data was preserved.\n' >&2
    exit 2
fi
backup=$(mktemp "$root/backup/preview-${SANETRADE_REVISION:0:12}.XXXXXXXX")
docker exec sanetrade-preview-db-1 pg_dump -U sanetrade -d sanetrade -Fc > "$backup"
target pg_restore -l < "$backup" > /dev/null
sha256sum "$backup" > "$backup.sha256"
target pg_restore -U sanetrade -d sanetrade --no-owner --no-acl --exit-on-error --single-transaction < "$backup"
# Delivery intent belongs to the source deployment. Preserve history without replay.
target psql -U sanetrade -d sanetrade -v ON_ERROR_STOP=1 -At <<'SQL'
UPDATE notification_recipient_event SET state='expired' WHERE state='queued';
UPDATE notification_recipient_event SET state='unknown' WHERE state='sending';
UPDATE notification_invitation SET expires_at=clock_timestamp() WHERE expires_at>clock_timestamp();
SELECT 'migration='||version_num FROM alembic_version;
SELECT 'active_recipients='||count(*) FROM notification_recipient WHERE deleted_at IS NULL;
SELECT 'approved_links='||count(*) FROM notification_recipient_link WHERE approved;
SQL
printf 'Snapshot verified. The private Production panel and its dispatcher are stopped.\n'
