#!/usr/bin/env bash
# Roll a source-only update. Existing dependencies, model, catalog and secrets stay on Forge.
set -euo pipefail
umask 077
cd /opt/forge-infra
cat AGENTS.md ITERATIONS.md >/dev/null
release=$PWD/releases/softline-preview-20261127
rev=${1:?supply Git commit}
sha=${2:?supply source archive checksum}
[[ "$rev" =~ ^[0-9a-f]{40}$ && "$sha" =~ ^[0-9a-f]{64}$ && -f "$release/active" ]]
exec 8>"$release/.install.lock"
flock 8
if [[ ${3:-} == --refresh ]] && ! grep -Fqx "$rev $sha" "$release/storefront-revision"; then
    echo 'Storefront revision changed; retry catalog reload with the current revision.' >&2
    exit 1
fi
if [[ ${3:-} == --deploy ]]; then
    read -r current _ < "$release/storefront-revision"
    [[ "$current" == "${4:?expected live revision}" ]] || { echo "Live revision changed during delivery" >&2; exit 1; }
fi
update="$release/updates/$rev"
tag="softline-search:storefront-${rev:0:12}"
standby="softline-standby-${rev:0:12}"
basefile="$release/preview-service.yml"
conf=nginx/nginx.conf
(cd "$update" && printf '%s  %s\n' "$sha" source.tar.gz | sha256sum -c -)
if [[ "${3:-}" != "--refresh" && -f "$update/complete" ]] && grep -Fqx "    image: $tag" "$basefile"; then exit 0; fi
if grep -q "server softline-preview:8955;" "$conf" && ! grep -q 'server softline-standby-' "$conf"; then :; else
    echo 'Root has changed. Read the current infrastructure journal before switching.' >&2; exit 1
fi
slot=$(mktemp -d "$update/run.XXXXXXXX")
cp "$basefile" "$slot/before.service.yml"
cp "$conf" "$slot/before.nginx"
legacy_analytics=1
if docker compose exec -T softline-preview grep -q '^_PUBLIC_TERM_MIN_SEARCHES =' /opt/smart-search/searchapp/analytics.py; then
    legacy_analytics=0
fi
mkdir "$slot/context"
tar -xzf "$update/source.tar.gz" -C "$slot/context"
chmod -R a+rX "$slot/context/searchapp" "$slot/context/migrations"
cat > "$slot/context/Dockerfile" <<'DOCKER'
FROM softline-search:preview-20261127
USER root
RUN pip install --no-cache-dir --disable-pip-version-check --no-deps --target /opt/smart-search/site \
    mcp==2.3.0 mcp-types==2.3.0 httpx2==2.16.2 httpcore2==2.16.2 \
    jsonschema==4.26.0 jsonschema-specifications==2025.9.1 referencing==0.37.0 \
    rpds-py==2026.9.1 sse-starlette==3.7.1 python-multipart==0.0.34 \
    PyJWT==2.15.1 cryptography==50.0.2 cffi==2.1.1 pycparser==3.12 \
    opentelemetry-api==1.45.2 truststore==0.10.5 attrs==26.1.0
USER 65532
COPY searchapp/ /opt/smart-search/searchapp/
COPY migrations/ /opt/smart-search/migrations/
DOCKER
docker build --network host --pull=false --tag "$tag" "$slot/context"
python3 - "$slot" "$tag" "$standby" "$legacy_analytics" <<'PY'
from pathlib import Path
import re,sys
work=Path(sys.argv[1]); tag,standby,legacy=sys.argv[2:]
before=(work/'before.service.yml').read_text()
rollback=before
if legacy == '1':
    rollback,n=re.subn(r'(?m)^(      SOFTLINE_PUBLIC_ANALYTICS:).*$',
                       r'\1 "0"', before)
    assert n<=1
    if not n:
        assert before.count('    environment:\n')==1
        rollback=before.replace('    environment:\n','    environment:\n      SOFTLINE_PUBLIC_ANALYTICS: "0"\n')
(work/'rollback.service.yml').write_text(rollback)
source,n=re.subn(r'(?m)^    image: softline-search:[\w.-]+$', '    image: '+tag, before)
assert n==1
# The first preview injected the assistant into a host copy of index.html.
# The storefront now ships its own assistant integration in the image.
source=re.sub(
    r'(?m)^      - /opt/forge-infra/releases/softline-preview-20261127/forge-index\.html:'
    r'/opt/smart-search/searchapp/web/index\.html:ro\n', '', source,
)
if 'SOFTLINE_PUBLIC_ANALYTICS:' not in source:
    assert source.count('    environment:\n')==1
    source=source.replace('    environment:\n','    environment:\n      SOFTLINE_PUBLIC_ANALYTICS: "1"\n')
if 'SOFTLINE_MCP_HOST:' not in source:
    source=source.replace('    environment:\n','    environment:\n      SOFTLINE_MCP_HOST: forge.sabini.ch\n')
if not re.search(r'(?m)^    networks:', source):
    source=source.replace('    environment:\n',
                          '    networks: [app, "${SOFTLINE_EXTERNAL_ASSIST_NETWORK:-app}"]\n    environment:\n')
assist_env = {
    'SOFTLINE_ASSIST_AUTO': 'false',
    'SOFTLINE_EXTERNAL_ASSIST_URL': '',
    'SOFTLINE_EXTERNAL_ASSIST_MODEL': '',
    'SOFTLINE_EXTERNAL_ASSIST_TOKEN_FILE': '',
    'SOFTLINE_EXTERNAL_ASSIST_TOKEN': '',
    'SOFTLINE_EXTERNAL_ASSIST_TIMEOUT': '4',
}
for key, default in assist_env.items():
    if not re.search(rf'(?m)^\s+{key}:', source):
        entry = f'      {key}: "${{{key}:-{default}}}"\n'
        source=source.replace('    environment:\n', '    environment:\n'+entry)
(work/'candidate.yml').write_text(source)
(work/'standby.yml').write_text(f'services:\n  {standby}:\n    container_name: {standby}\n    extends:\n      file: {work}/candidate.yml\n      service: preview\n    networks: [app]\n')
cfg=(work/'before.nginx').read_text(); original='server softline-preview:8955;'
assert cfg.count(original)==1
(work/'standby.nginx').write_text(cfg.replace(original, f'server {standby}:8955;'))
PY
temp=(docker compose -f docker-compose.yml -f "$slot/standby.yml")
"${temp[@]}" config --quiet
ready() {
    local cid=$1
    for _ in {1..180}; do
        case "$(docker inspect --format '{{.State.Status}}:{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$cid")" in
            running:healthy) return 0 ;;
            exited:*|dead:*|running:unhealthy) return 1 ;;
        esac
        sleep 1
    done
    return 1
}
home_sha=$(sha256sum "$slot/context/searchapp/web/index.html")
home_sha=${home_sha%% *}
check_home() {
    local actual
    actual=$("$@" | sha256sum) || return
    if [[ ${actual%% *} != "$home_sha" ]]; then
        echo 'The candidate did not serve the packaged storefront homepage.' >&2
        return 1
    fi
}
check_container_home() {
    check_home docker exec "$1" python -c '
import sys, urllib.request
with urllib.request.urlopen("http://127.0.0.1:8955/", timeout=5) as response:
    sys.stdout.buffer.write(response.read())
'
}
switch_proxy() {
    local expected=$1 next=$2
    cmp -s "$conf" "$expected" || { echo 'Nginx changed during update' >&2; return 1; }
    docker compose exec -T nginx sh -ec 'cat >/tmp/softline-switch.conf; nginx -t -c /tmp/softline-switch.conf' < "$next" || return 1
    cat "$next" > "$conf" && docker compose exec -T nginx nginx -t && docker compose exec -T nginx nginx -s reload
}
probe_public() {
    curl -fsS --max-time 4 --resolve forge.sabini.ch:443:127.0.0.1 https://forge.sabini.ch/health/ready |
        python3 -c 'import sys,json; r=json.load(sys.stdin);assert r["semantic"] and r["offer_evidence"]' &&
    check_home curl -fsS --max-time 4 --resolve forge.sabini.ch:443:127.0.0.1 https://forge.sabini.ch/
}
health() {
    # A graceful reload can accept one last connection on the old upstream.
    local attempt
    for attempt in {1..14}; do
        if probe_public 2>/dev/null; then return 0; fi
        sleep 1
    done
    probe_public
}
rollback_audience_is_safe() {
    [[ "$legacy_analytics" == 0 ]] || docker compose exec -T softline-preview python -c '
import sys, urllib.error, urllib.request
try:
    urllib.request.urlopen("http://127.0.0.1:8955/api/v1/analytics/public/search-queries", timeout=5)
except urllib.error.HTTPError as error:
    sys.exit(0 if error.code == 404 else 1)
sys.exit(1)
'
}
cleanup() {
    local status=$?
    trap - EXIT
    if (( status != 0 )); then
        echo "Storefront rollout interrupted; artifacts: $slot" >&2
        if cmp -s "$conf" "$slot/standby.nginx" || cmp -s "$conf" "$slot/before.nginx"; then
            if cmp -s "$basefile" "$slot/candidate.yml" ||
                    { cmp -s "$conf" "$slot/standby.nginx" && cmp -s "$basefile" "$slot/before.service.yml"; }; then
                if [[ "$legacy_analytics" == 0 ]] || cmp -s "$conf" "$slot/standby.nginx" ||
                        { ready "$standby" && switch_proxy "$slot/before.nginx" "$slot/standby.nginx"; }; then
                    cp "$slot/rollback.service.yml" "$basefile"
                    if docker compose up -d --no-deps softline-preview && ready "$(docker compose ps -q softline-preview)" &&
                            rollback_audience_is_safe; then
                        if cmp -s "$conf" "$slot/standby.nginx"; then switch_proxy "$slot/standby.nginx" "$slot/before.nginx"; fi
                    fi
                fi
            fi
        fi
    fi
    if ! grep -Fq "server $standby:" "$conf"; then "${temp[@]}" rm -fs "$standby" >/dev/null; fi
    exit "$status"
}
trap cleanup EXIT
# Additive migrations run on the candidate while the previous release still serves traffic.
# A failed migration rolls back before any upstream is changed.
if [[ ${3:-} != --refresh ]]; then
    "${temp[@]}" run --rm --no-deps -T -e "PGOPTIONS=-c lock_timeout=5s" "$standby" python -m searchapp.cli migrate
fi
"${temp[@]}" up -d --no-deps "$standby"
ready "$standby"
check_container_home "$standby"
switch_proxy "$slot/before.nginx" "$slot/standby.nginx"
health
cmp -s "$basefile" "$slot/before.service.yml"
cp "$slot/candidate.yml" "$basefile"
docker compose up -d --no-deps --force-recreate softline-preview
primary=$(docker compose ps -q softline-preview)
ready "$primary"
check_container_home "$primary"
switch_proxy "$slot/standby.nginx" "$slot/before.nginx"
health
printf '%s %s\n' "$rev" "$sha" > "$release/storefront-revision"
touch "$update/complete"
printf '\n## %s · обновление витрины поиска\n\nРевизия %s, образ %s. Проверены готовность обоих контейнеров и публичный маршрут. Исходный архив и контрольная сумма выпуска в releases/softline-preview-20261127/updates/%s и storefront-revision.\n' "$(date -u +%FT%TZ)" "$rev" "$tag" "$rev" >> ITERATIONS.md
