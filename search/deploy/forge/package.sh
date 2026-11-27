#!/usr/bin/env bash
# Assemble the four private runtime artifacts for the November Forge preview.
set -euo pipefail
if [[ $# != 5 ]]; then
    echo "Usage: $0 OUTPUT_DIR E5_DIR PG_CONTAINER PG_DATABASE PG_USER" >&2
    exit 2
fi
umask 077
out=$(realpath -m "$1")
model=$(realpath "$2")
pg=$3
database=$4
reader=$5
image=softline-search:preview-20261127
root=$(cd "$(dirname "$0")/../.." && pwd)
[[ ! -e "$out" && -d "$(dirname "$out")" ]] || { echo "Use a new output directory under an existing parent" >&2; exit 1; }
stage=$(mktemp -d "$(dirname "$out")/.preview.XXXXXXXX")
container=
cleanup() {
    if [[ -n "$container" ]]; then docker container rm "$container" >/dev/null; fi
    rm -rf -- "$stage"
}
trap cleanup EXIT
python3 "$root/scripts/fetch_model.py" --verify-only "$model"
mkdir -p "$stage/src" "$stage/e5-small" "$stage/runtime"
for name in REVISION config.json model.safetensors sentencepiece.bpe.model special_tokens_map.json tokenizer.json tokenizer_config.json; do
    cp "$model/$name" "$stage/e5-small/"
done
tar -C "$stage" -czf "$stage/runtime/model.tar.gz" e5-small
container=$(docker create --network none "$image")
for name in searchapp migrations; do
    docker cp "$container:/opt/smart-search/$name" "$stage/src/"
done
tar --exclude='__pycache__' --exclude='*.pyc' -C "$stage/src" -czf "$stage/runtime/runtime-source.tar.gz" .
docker image save "$image" | gzip -1 > "$stage/runtime/image.tar.gz"
tables=()
for name in catalog_categories catalog_offers search_documents search_vectors catalog_snapshots; do
    tables+=(--table="public.$name")
done
docker exec "$pg" pg_dump -U "$reader" -d "$database" --data-only --format=custom --no-acl --no-owner "${tables[@]}" > "$stage/runtime/catalog.dump"
(cd "$stage/runtime" && sha256sum catalog.dump image.tar.gz model.tar.gz runtime-source.tar.gz > RUNTIME-SHA256SUMS)
mv -T -- "$stage/runtime" "$out"
