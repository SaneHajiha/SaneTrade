#!/usr/bin/env bash
set -euo pipefail
umask 077
root=/opt/sanetrade-preview
private="$root/owner-private"
wheel="$root/incoming/segno-1.6.6-py3-none-any.whl"
rev=$(docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' sanetrade-preview-panel-1)
[[ "$rev" =~ ^[0-9a-f]{40}$ ]]
release="$root/releases/$rev"
install -d -m 0700 "$private"
mounts=(--mount "type=bind,src=$release/infra,dst=/app/infra,readonly"
        --mount "type=bind,src=$private,dst=/private")
image="sanetrade-preview:$rev"
case "${1:-}" in
    owner)
        printf '%s  %s\n' 28c7d081ed0cf935e0411293a465efd4d500704072cdb039778a2ab8736190c7 "$wheel" | sha256sum --status -c
        if [[ ! -s "$private/owner.json" ]]; then
            docker run --rm -it --network none --user 0:0 "${mounts[@]}" \
                --mount "type=bind,src=$root/incoming/provision_preview_auth.py,dst=/app/infra/provision_preview_auth.py,readonly" "$image" \
                /app/.venv/bin/python -m infra.provision_preview_auth --login owner \
                --config /private/owner.json --enrollment /private/totp.uri --recovery /private/recovery.txt
        fi
        docker run --rm -it --network none --user 0:0 "${mounts[@]}" \
            --mount "type=bind,src=$wheel,dst=/segno.whl,readonly" -e PYTHONPATH=/segno.whl \
            "$image" /app/.venv/bin/python -c 'from pathlib import Path; import segno; segno.make_qr(Path("/private/totp.uri").read_text().strip()).terminal(compact=True)'
        read -r -p "Scan with your authenticator, then press Enter. " _
        printf '\033[3J\033[H\033[2J'
        ;;
    bale|telegram)
        docker run --rm -it --network host --user 0:0 "${mounts[@]}" "$image" \
            /app/.venv/bin/python -m infra.provision_bots "$1" --config "/private/$1.json"
        ;;
    *) exit 2 ;;
esac
