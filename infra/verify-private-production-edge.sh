#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
umask 077
work=$(mktemp -d /run/sanetrade-edge.XXXXXXXX)
cleanup() {
    if [[ -s "$work/nginx.pid" ]]; then
        nginx -c "$work/nginx.conf" -s quit
    fi
}
trap cleanup EXIT
sed -e 's/listen 80;/listen 127.0.0.1:18080;/' \
    -e 's/listen 443 ssl;/listen 127.0.0.1:18443 ssl;/' \
    -e "s|/var/log/nginx/sanetrade-access.log|$work/access.log|g" \
    infra/nginx/trade.sanehajiha.ir.conf > "$work/site.conf"
cat > "$work/nginx.conf" <<EOF
pid $work/nginx.pid;
error_log $work/error.log warn;
events { worker_connections 64; }
http { include /etc/nginx/mime.types; include $work/site.conf; }
EOF
nginx -t -c "$work/nginx.conf"
nginx -c "$work/nginx.conf"
domain=trade.sanehajiha.ir
tls=(curl --silent --show-error --max-time 8 --resolve "$domain:18443:127.0.0.1")
base="https://$domain:18443"
expect() {
    local code=$1 path=$2
    shift 2
    test "$("${tls[@]}" -o /dev/null -w '%{http_code}' "$base$path" "$@")" = "$code"
    printf 'PASS %s %s\n' "$path" "$code"
}
redirect=$(curl --silent --show-error --max-time 8 --resolve "$domain:18080:127.0.0.1" \
    -o /dev/null -w '%{http_code} %{redirect_url}' "http://$domain:18080/")
test "$redirect" = "308 https://$domain/"
echo 'PASS HTTP redirect to the canonical HTTPS origin'
expect 200 /
expect 403 /v1/panel-readiness
expect 403 /v1/capture-status
expect 403 /v1/auth/login -X POST -H 'Origin: https://example.invalid' -H 'Content-Type: application/json' --data '{}'
expect 403 /v1/live/capture-status --http1.1 -H "Origin: https://$domain" \
    -H 'Connection: Upgrade' -H 'Upgrade: websocket' -H 'Sec-WebSocket-Version: 13' \
    -H 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ=='
for path in /health /ready /metrics /openapi.json /docs /redoc; do expect 404 "$path"; done
"${tls[@]}" -D "$work/headers" -o /dev/null "$base/"
for header in Content-Security-Policy X-Content-Type-Options X-Frame-Options Referrer-Policy Permissions-Policy; do
    grep -qi "^$header:" "$work/headers"
done
echo 'PASS TLS verification and security headers'
printf 'PRIVATE_EDGE_CHECKS_PASSED %s\n' "$work"
