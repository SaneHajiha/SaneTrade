#!/usr/bin/env bash
set -euo pipefail

revision=$1
[[ $revision =~ ^[0-9a-f]{40}$ ]]
source_dir=$(cd -- "$2" && pwd)
stage="/var/www/sanetrade-landing/releases/$revision"
active=/etc/nginx/sites-available/sanetrade-production
private=/run/sanetrade-landing-preflight

exec 9>/run/lock/sanetrade-landing.lock
flock -n 9

install -d -m 0755 "$stage"
for file in index.html landing.css landing.js; do
    install -m 0644 "$source_dir/apps/landing/$file" "$stage/$file"
done
install -m 0644 "$source_dir/infra/nginx/public-landing.locations.conf" "$stage/locations.conf"
install -m 0644 "$source_dir/infra/check-public-landing.sh" "$stage/check.sh"

# Clone the installed virtual host, including any independently managed support-demo location.
install -d -m 0700 "$private"
if [[ -s "$private/nginx.pid" ]]; then
    nginx -c "$private/nginx.conf" -s quit
    for _ in {1..20}; do [[ -e "$private/nginx.pid" ]] || break; sleep .1; done
    test ! -e "$private/nginx.pid"
fi
sed "s|/var/www/sanetrade-landing/current|$stage|g" "$stage/locations.conf" > "$private/locations.conf"
awk -v include_line="    include $private/locations.conf;" '
    /include \/var\/www\/sanetrade-landing\/current\/locations.conf;/ { next }
    /^    location = \/v1\/auth\/login \{/ { print include_line }
    { print }
' "$active" | sed -e 's/    listen 80;/    listen 127.0.0.1:18080;/' \
    -e 's/    listen 443 ssl;/    listen 127.0.0.1:18443 ssl;/' \
    -e "s|/var/log/nginx/sanetrade-access.log|$private/access.log|" \
    > "$private/site.conf"
test "$(grep -cF "include $private/locations.conf;" "$private/site.conf")" = 1
cat > "$private/nginx.conf" <<EOF
pid $private/nginx.pid;
error_log $private/error.log warn;
events { worker_connections 64; }
http {
    include /etc/nginx/mime.types;
    include /etc/nginx/conf.d/sanetrade-melipayamak-support-zone.conf;
    include $private/site.conf;
}
EOF
nginx -t -c "$private/nginx.conf"
nginx -c "$private/nginx.conf" 9>&-
bash "$stage/check.sh" 18443
redirect=$(curl --silent --show-error --max-time 8 \
    --resolve trade.sanehajiha.ir:18080:127.0.0.1 -o /dev/null -w '%{http_code} %{redirect_url}' \
    http://trade.sanehajiha.ir:18080/)
test "$redirect" = '308 https://trade.sanehajiha.ir/'
printf 'PRIVATE_LANDING_PREFLIGHT_PASS %s\n' "$revision"
