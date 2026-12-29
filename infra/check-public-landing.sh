#!/usr/bin/env bash
set -euo pipefail

domain=trade.sanehajiha.ir
base="https://$domain"
curl_args=(--silent --show-error --max-time 10)
if [[ $# = 1 ]]; then
    [[ $1 =~ ^[1-9][0-9]{0,4}$ ]] && (( $1 <= 65535 ))
    curl_args+=(--resolve "$domain:$1:127.0.0.1")
    base="$base:$1"
fi

scratch=$(mktemp -d)
trap 'rm -f -- "$scratch/body" "$scratch/headers"; rmdir -- "$scratch"' EXIT

expect() {
    local expected=$1 path=$2 result
    shift 2
    result=$(curl "${curl_args[@]}" -o "$scratch/body" -D "$scratch/headers" \
        -w '%{http_code}' "$base$path" "$@")
    [[ $result = "$expected" ]] || { printf 'FAIL %s expected %s got %s\n' "$path" "$expected" "$result"; return 1; }
    printf 'PASS %s %s\n' "$path" "$result"
}

expect 200 /
grep -q '<title>سن‌ترید | پژوهش و پایش بازار</title>' "$scratch/body"
grep -q 'href="/login"' "$scratch/body"
for header in content-security-policy x-content-type-options x-frame-options strict-transport-security; do
    grep -qi "^$header:" "$scratch/headers"
done
expect 200 /landing.css
grep -qi '^content-type: text/css' "$scratch/headers"
expect 200 /landing.js
grep -Eqi '^content-type: (application|text)/javascript' "$scratch/headers"
expect 200 /login
grep -q '<div id="root"></div>' "$scratch/body"
expect 200 /manifest.webmanifest
expect 403 /v1/panel-readiness
expect 403 /v1/capture-status
expect 403 /v1/workspace/runs
expect 403 /v1/auth/users
expect 403 /v1/auth/login -X POST -H 'Origin: https://example.invalid' -H 'Content-Type: application/json' --data '{}'
expect 401 /support/melipayamak/demo.html
expect 404 /ready
expect 404 /openapi.json
