#!/usr/bin/env bash
# Build on a Linux x86-64 host with the CPU lock, then ship the immutable image.
set -eu
tag=${1:?supply a local image tag}
root=$(cd "$(dirname "$0")/../.." && pwd)
context=$(mktemp -d)
trap 'rm -rf -- "$context"' EXIT
cd "$root"
uv pip install --python 3.12 --link-mode copy --target "$context/site" \
  -r requirements-cpu.txt --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
chmod -R a+rX "$context/site"
tar --exclude='__pycache__' --exclude='*.pyc' -cf - searchapp migrations | tar -xf - -C "$context"
chmod -R a+rX "$context/searchapp" "$context/migrations"
cp deploy/forge/Dockerfile "$context/Dockerfile"
docker build --network=none -t "$tag" "$context"
