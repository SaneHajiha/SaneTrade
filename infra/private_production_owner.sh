#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ -t 0 && -t 1 ]] || { echo 'Use a private interactive SSH terminal.' >&2; exit 2; }
release=$(cd -- "$(dirname -- "$0")/.." && pwd)
root=/opt/sanetrade-production
preview=/opt/sanetrade-preview
wheel="$preview/incoming/segno-1.6.6-py3-none-any.whl"
revision=${SANETRADE_REVISION:?Specify the tested Preview image revision}
[[ "$revision" =~ ^[a-f0-9]{40}$ ]]
test -d "$root/secrets"
test ! -e "$root/secrets/owner.json" || { echo 'Production owner is already enrolled.'; exit 0; }
exec 9>"$root/secrets/enrollment.lock"
flock -n 9 || { echo 'Enrollment is already running.' >&2; exit 2; }
test ! -e "$root/secrets/owner.json" || exit 0
printf '%s  %s\n' 28c7d081ed0cf935e0411293a465efd4d500704072cdb039778a2ab8736190c7 "$wheel" | sha256sum --status -c
pending="$root/secrets/owner-pending"
install -d -m 0700 "$pending"
if [[ ! -s "$pending/verified.json" ]]; then
    docker run --rm -it --network none --user 0:0 --cap-drop ALL \
        --security-opt no-new-privileges --read-only \
        --mount "type=bind,src=$release/infra,dst=/app/infra,readonly" \
        --mount "type=bind,src=$preview/owner-private/owner.json,dst=/prior.json,readonly" \
        --mount "type=bind,src=$pending,dst=/pending" \
        --mount "type=bind,src=$wheel,dst=/segno.whl,readonly" \
        -e PYTHONPATH=/segno.whl "sanetrade-preview:$revision" \
        /app/.venv/bin/python -m infra.private_production_owner
fi
install -d -m 0700 -o 10001 -g 10001 "$root/auth-state"
install -m 0440 -o root -g 10001 "$pending/verified.json" "$pending/ready.json"
ln -- "$pending/ready.json" "$root/secrets/owner.json"
rm -- "$pending/ready.json" "$pending/verified.json" "$pending/owner.json" \
    "$pending/totp.uri" "$pending/password" "$pending/recovery"
rmdir -- "$pending"
printf 'PRODUCTION_OWNER_ENROLLED\n'
