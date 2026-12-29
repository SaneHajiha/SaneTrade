#!/usr/bin/env bash
set -euo pipefail

revision=$1
[[ $revision =~ ^[0-9a-f]{40}$ ]]
base=/var/www/sanetrade-landing
stage="$base/releases/$revision"
active=/etc/nginx/sites-available/sanetrade-production
include='    include /var/www/sanetrade-landing/current/locations.conf;'
private=/run/sanetrade-landing-preflight

exec 9>/run/lock/sanetrade-landing.lock
flock -n 9
[[ -f "$stage/locations.conf" && -f "$stage/check.sh" ]]
grep -qF "root $stage;" "$private/locations.conf"
bash "$stage/check.sh" 18443

umask 077
backup=$(mktemp -d /var/backups/sanetrade-landing.XXXXXXXX)
cp --preserve=mode,ownership -- "$active" "$backup/nginx-site"
if [[ -L "$base/current" ]]; then
    readlink -- "$base/current" > "$backup/previous-release"
else
    [[ ! -e "$base/current" ]]
    touch "$backup/previous-release"
fi
candidate="$active.sanetrade-landing-next"
next="$base/.current-next"
[[ ! -e "$candidate" && ! -L "$next" && ! -e "$next" ]]

restore() {
    cp --preserve=mode,ownership -- "$backup/nginx-site" "$candidate"
    mv -Tf -- "$candidate" "$active"
    if [[ -s "$backup/previous-release" ]]; then
        ln -sfn -- "$(cat "$backup/previous-release")" "$next"
        mv -Tf -- "$next" "$base/current"
    else
        [[ ! -L "$base/current" ]] || unlink -- "$base/current"
    fi
    nginx -t && systemctl reload nginx
}
rollback_on_error() {
    local code=$?
    if (( code != 0 )); then
        restore
        printf 'LANDING_ROLLBACK %s\n' "$backup"
    fi
}
trap rollback_on_error EXIT

cp --preserve=mode,ownership -- "$active" "$candidate"
if ! grep -qFx "$include" "$active"; then
    awk -v include_line="$include" '
        /^    location = \/v1\/auth\/login \{/ { print include_line }
        { print }
    ' "$active" > "$candidate"
fi
test "$(grep -cFx "$include" "$candidate")" = 1
ln -s -- "$stage" "$next"
mv -Tf -- "$next" "$base/current"
mv -Tf -- "$candidate" "$active"
nginx -t
systemctl reload nginx
for _ in {1..20}; do
    status=$(curl --silent --max-time 2 --resolve trade.sanehajiha.ir:443:127.0.0.1 \
        -o /dev/null -w '%{http_code}' https://trade.sanehajiha.ir/landing.css) || status=000
    [[ $status != 200 ]] || break
    sleep .25
done
bash "$stage/check.sh" 443
trap - EXIT
printf 'PUBLIC_LANDING_ACTIVE %s\nBackup %s\n' "$revision" "$backup"
