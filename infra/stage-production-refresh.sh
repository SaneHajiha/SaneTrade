#!/usr/bin/env bash
set -euo pipefail
umask 077
root=/opt/sanetrade-production
test "$(stat -c '%a:%u' "$root/backup")" = 700:0
target() { docker exec -i sanetrade-production-db-1 "$@"; }
backup=$(mktemp "$root/backup/preview-refresh.XXXXXXXX")
suffix=${backup##*.}
database="release_${suffix,,}"
[[ "$database" =~ ^release_[a-z0-9]{8}$ ]]
docker exec sanetrade-preview-db-1 pg_dump -U sanetrade -d sanetrade -Fc > "$backup"
sha256sum "$backup" > "$backup.sha256"
target pg_restore -l < "$backup" > /dev/null
target createdb -U sanetrade "$database" < /dev/null
target pg_restore -U sanetrade -d "$database" --no-owner --no-acl --exit-on-error --single-transaction < "$backup"
target psql -U sanetrade -d "$database" -v ON_ERROR_STOP=1 -At <<'SQL'
BEGIN;
UPDATE notification_recipient_event SET state='expired' WHERE state='queued';
UPDATE notification_recipient_event SET state='unknown' WHERE state='sending';
UPDATE notification_invitation SET expires_at=clock_timestamp() WHERE expires_at>clock_timestamp();
COMMIT;
SELECT 'migration='||version_num FROM alembic_version;
SELECT 'approved_links='||count(*) FROM notification_recipient_link WHERE approved;
SELECT channel||'/'||state||'='||count(*) FROM notification_recipient_event GROUP BY channel,state ORDER BY channel,state;
SQL
printf 'PRIVATE_SNAPSHOT_READY database=%s\n' "$database"
