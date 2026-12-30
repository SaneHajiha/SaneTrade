#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "$0")/.."
revision=$(git rev-parse HEAD)
[[ "$revision" =~ ^[0-9a-f]{40}$ ]]
archive_dir=${1:-}
panel="sanetrade-preview:$revision"
worker="sanetrade-research-release:$revision"

docker build --platform linux/amd64 --build-arg "SANETRADE_REVISION=$revision" \
    --tag "$panel" --file infra/Dockerfile.core .
docker build --platform linux/amd64 --build-arg "RELEASE_IMAGE=$panel" \
    --tag "$worker" --file infra/Dockerfile.research-bundle .

for image in "$panel" "$worker"; do
    test "$(docker image inspect -f '{{.Config.User}}' "$image")" = 10001:10001
    test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = "$revision"
done
docker run --rm --network none --read-only "$panel" /app/.venv/bin/python -c \
    'from pathlib import Path; from services.api.main import make_app; make_app(); assert Path("/app/web/index.html").is_file() and Path("/app/tools/blind_review_page.html").is_file()'
docker run --rm --network none --read-only -e SANETRADE_RESEARCH_PYTHON=/opt/pilot/bin/python \
    "$worker" /app/.venv/bin/python -c \
    'import json; from services.api.optuna_pilot import pilot_section; assert len(json.loads(pilot_section(dict(seed=247,end=2,history=[],sampler="optuna_rules"))))==2'

if [[ -n "$archive_dir" ]]; then
    install -d -m 0700 "$archive_dir"
    out="$(realpath "$archive_dir")"
    (
        printf 'revision %s\n' "$revision"
        git show -s --format='tree %T'
        docker image inspect -f '{{index .RepoTags 0}} {{.Id}}' "$panel" "$worker"
        sha256sum uv.lock research-requirements.lock apps/web/package-lock.json
    ) > "$out/release-manifest.txt"
    docker save "$panel" "$worker" | gzip -1 > "$out/sanetrade-linux-amd64.tar.gz"
    (cd "$out" && sha256sum sanetrade-linux-amd64.tar.gz release-manifest.txt > SHA256SUMS)
fi
printf 'RELEASE_IMAGES_VERIFIED %s\n' "$revision"
