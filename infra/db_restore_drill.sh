#!/bin/sh
set -eu
umask 077
backup="$(mktemp /tmp/sanetrade-db-drill.XXXXXX)"
test_db="restore_drill_$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
created=0
cleanup() {
  if [ "$created" -eq 1 ]; then
    dropdb --username=sanetrade --if-exists "$test_db"
  fi
  rm -f -- "$backup"
}
trap cleanup EXIT
pg_dump --username=sanetrade --format=custom --file="$backup" sanetrade
createdb --username=sanetrade --template=template0 "$test_db"
created=1
pg_restore --username=sanetrade --exit-on-error --dbname="$test_db" "$backup"
compare() {
  psql --username=sanetrade --dbname="$1" --no-psqlrc --tuples-only --no-align \
    --set=ON_ERROR_STOP=1 \
    --command="SELECT version_num FROM alembic_version; SELECT name FROM roles ORDER BY name;"
}
expected="$(compare sanetrade)"
actual="$(compare "$test_db")"
test "$expected" = "$actual"
test -n "$expected"
printf '%s\n' "Backup archive SHA-256: $(sha256sum "$backup" | cut -d ' ' -f1)"
printf '%s\n' "Restore verified in a disposable database: Alembic revision and role rows match."
