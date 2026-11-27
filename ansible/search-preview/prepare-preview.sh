#!/usr/bin/env bash
# Installs a self-contained preview into a new database on an existing Forge cluster.
set -euo pipefail
infra=/opt/forge-infra
release=$infra/releases/softline-preview-20261127
cd "$infra"
cat AGENTS.md ITERATIONS.md >/dev/null
exec 8>"$release/.install.lock"
flock 8
umask 077
cd "$release/runtime"
sha256sum -c RUNTIME-SHA256SUMS
docker load -i image.tar.gz
if [[ ! -e e5-small ]]; then
    staging=$(mktemp -d "$release/runtime/.weights.XXXXXXXX")
    tar -xzf model.tar.gz --no-same-owner -C "$staging"
    chmod -R a+rX "$staging/e5-small"
    mv "$staging/e5-small" e5-small
    rmdir "$staging"
fi
# The Store's chat target is configured by its host. Forge exposes the PM's optional component.
image_source=$(mktemp "$release/.image-source.XXXXXXXX")
docker run --rm --network none --read-only --user 0:0 --cap-drop ALL --security-opt no-new-privileges --entrypoint tar softline-search:preview-20261127 \
    --exclude=__pycache__ -C /opt/smart-search -czf - searchapp migrations > "$image_source"
mv -T "$image_source" "$release/image-source.tar.gz"
(cd "$release" && sha256sum image-source.tar.gz > IMAGE-SOURCE-SHA256)
tar -xOzf "$release/image-source.tar.gz" searchapp/web/index.html | python3 -c 'import sys
page=sys.stdin.read()
assert page.count("</head>")==1 and page.count("</body>")==1
page=page.replace("</head>", """  <script type="module" src="/assistant/pixel-assistant.js"></script>\n</head>""")
print(page.replace("</body>", """  <pixel-assistant position="bottom-left"></pixel-assistant>\n</body>"""))
' > "$release/forge-index.html"
chmod 0644 "$release/forge-index.html"
cd "$infra"
admin=(docker compose exec -T postgres psql -X -v ON_ERROR_STOP=1 -U search)
flag="$release/.owns-preview-db"
if [[ ! -e "$flag" ]]; then
    occupied=$("${admin[@]}" -d search -Atc "SELECT EXISTS(SELECT FROM pg_database WHERE datname='softline_preview') OR EXISTS(SELECT FROM pg_roles WHERE rolname='softline_preview')")
    [[ "$occupied" = f ]] || { echo 'The preview database or role already exists outside this release.' >&2; exit 1; }
    touch "$flag"
fi
install -d -m 0500 -o 65532 -g 65532 "$release/secrets"
for name in db analytics orders; do
    if [[ ! -s "$release/secrets/$name" ]]; then
        tmp=$(mktemp "$release/secrets/.new.XXXXXXXX")
        openssl rand -hex 32 > "$tmp"
        chown 65532:65532 "$tmp"
        chmod 0400 "$tmp"
        mv -T "$tmp" "$release/secrets/$name"
    fi
done
if [[ $("${admin[@]}" -d search -Atc "SELECT count(*) FROM pg_roles WHERE rolname='softline_preview'") = 0 ]]; then
    pw=$(cat "$release/secrets/db")
    [[ "$pw" =~ ^[0-9a-f]{64}$ ]]
    printf "CREATE ROLE softline_preview LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '%s';\n" "$pw" | "${admin[@]}" -d search
    unset pw
fi
if [[ $("${admin[@]}" -d search -Atc "SELECT count(*) FROM pg_database WHERE datname='softline_preview'") = 0 ]]; then
    "${admin[@]}" -d search -c 'CREATE DATABASE softline_preview OWNER softline_preview'
fi
"${admin[@]}" -d softline_preview -c 'CREATE EXTENSION IF NOT EXISTS vector; CREATE EXTENSION IF NOT EXISTS pg_trgm;'
docker compose run --rm --no-deps softline-preview python -m searchapp.cli migrate
n=$("${admin[@]}" -d softline_preview -Atc 'SELECT count(*) FROM catalog_offers')
if [[ "$n" = 0 ]]; then
    docker compose exec -T postgres pg_restore -U search -d softline_preview -1 --no-owner --no-acl --exit-on-error < "$release/runtime/catalog.dump"
fi
n=$("${admin[@]}" -d softline_preview -Atc "SELECT count(*) FROM catalog_offers WHERE quality_status IS NOT NULL")
[[ "$n" = 136040 ]] || { echo "Unexpected projected offer count $n" >&2; exit 1; }
"${admin[@]}" -d softline_preview -c 'SELECT refresh_catalog_title_terms(); REFRESH MATERIALIZED VIEW catalog_query_categories; ANALYZE;'
docker compose up -d --no-deps softline-preview
for i in {1..180}; do
    if docker compose exec -T softline-preview python -c "import json,urllib.request; r=json.load(urllib.request.urlopen('http://127.0.0.1:8955/health/ready',timeout=4)); assert r['semantic'] and r['offer_evidence']; print(r)" 2>/dev/null; then
        exit 0
    fi
    sleep 1
done
echo 'Internal readiness deadline expired' >&2
exit 1
