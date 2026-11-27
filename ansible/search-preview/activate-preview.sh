#!/usr/bin/env bash
# Switch the verified root upstream without interrupting existing nginx workers.
set -euo pipefail
infra=/opt/forge-infra
release=$infra/releases/softline-preview-20261127
cd "$infra"
cat AGENTS.md ITERATIONS.md >/dev/null
exec 8>"$release/.install.lock"
flock 8
cfg=nginx/nginx.conf
before=$(mktemp "$release/nginx.before.XXXXXXXX")
next=$(mktemp "$release/nginx.candidate.XXXXXXXX")
cp "$cfg" "$before"
python3 - "$before" "$next" <<'PY'
import re,sys
from pathlib import Path
raw=Path(sys.argv[1]).read_text()
m=re.search(r'upstream\s+forge_app\s*\{[^}]*\}',raw)
if not m or not re.search(r'\bserver\s+placeholder:80;',m[0]):
    raise SystemExit("Root upstream changed; refusing to overwrite it")
upstream=re.sub(r'(\bserver\s+)placeholder:80;',r'\g<1>softline-preview:8955;',m[0], count=1)
raw=raw[:m.start()]+upstream+raw[m.end():]
anchor='        location /assistant/ {'
if raw.count(anchor)!=1: raise SystemExit("Assistant location changed")
raw=raw.replace(anchor,'        location = /preview/ { return 302 /; }\n\n'+anchor)
Path(sys.argv[2]).write_text(raw)
PY
docker compose exec -T nginx sh -c 'cat >/tmp/softline-preview-nginx.conf && nginx -t -c /tmp/softline-preview-nginx.conf' < "$next"
cmp -s "$before" "$cfg" || { echo 'Nginx config changed during verification' >&2; exit 1; }
rollback() {
    if cmp -s "$next" "$cfg"; then
        cat "$before" > "$cfg"
        docker compose exec -T nginx nginx -t && docker compose exec -T nginx nginx -s reload
    fi
}
trap rollback ERR
# nginx.conf is mounted as a single file; retain its inode.
cat "$next" > "$cfg"
docker compose exec -T nginx nginx -t
docker compose exec -T nginx nginx -s reload
get=(curl --fail --silent --show-error --max-time 15 --resolve forge.sabini.ch:443:127.0.0.1)
for try in {1..15}; do
    if "${get[@]}" https://forge.sabini.ch/health/ready | python3 -c 'import json,sys; r=json.load(sys.stdin);assert r["semantic"] and r["offer_evidence"]' 2>/dev/null; then break; fi
    sleep 1
done
"${get[@]}" https://forge.sabini.ch/health/ready | python3 -c 'import json,sys; r=json.load(sys.stdin);assert r["offer_evidence"] and r["semantic"];print(r)'
"${get[@]}" https://forge.sabini.ch/ | grep -q 'Поиск по каталогу'
"${get[@]}" https://forge.sabini.ch/assistant/ -o /dev/null
"${get[@]}" https://forge.sabini.ch/assistant/pixel-assistant.js -o /dev/null
"${get[@]}" https://forge.sabini.ch/api/v1/search -H 'Content-Type: application/json' --data '{"query":"астра линукс","limit":4}' | python3 -c 'import json,sys; r=json.load(sys.stdin); assert r["status"]=="ok" and r["primary"];print(len(r["primary"]),r["primary"][0]["title"])'
trap - ERR
cp "$before" "$release/nginx.rollback.conf"
touch "$release/active"
printf '\n## %s · запуск промежуточного поиска на главной\n\nВнутренний softline-preview, отдельная БД softline_preview, Compose-блок в docker-compose.yml. Поиск на /, служба Ключика на /assistant/. Проверены TLS, готовность, реальный запрос и ответ ассистента. Nginx применил проверенный конфиг через graceful reload. Файлы воспроизведения и отката в releases/softline-preview-20261127.\n' "$(date -u +%FT%TZ)" >> ITERATIONS.md
python3 - <<'PY'
from pathlib import Path
p=Path("AGENTS.md")
s=p.read_text()
line="| Умный поиск (промежуточная версия) | `softline-search:preview-20261127` | сервис `softline-preview` | да, через главную и `/api/v1/` |\n"
marker="| Временный backend |"
if line not in s and marker in s: s=s.replace(marker,line+marker,1)
s=s.replace("HTTPS-сервер проксирует `/` на `http://placeholder:80`, пока настоящее приложение не развернуто.", "HTTPS-сервер направляет `/` во внутренний сервис `softline-preview:8955`. Для Ключика работает отдельный маршрут `/assistant/`. Контейнер placeholder сохранён для отката.")
s=s.replace("Приложение умного поиска, embedding worker, outbox worker, аналитические дашборды.", "Отдельный embedding worker и outbox worker. Промежуточные поиск и аналитика уже доступны на главной и по `/analytics`.")
p.write_text(s)
PY
cat > "$release/STATUS.md" <<'MD'
# Промежуточный поиск запущен

Главная — https://forge.sabini.ch/. Панель — https://forge.sabini.ch/analytics. OpenAPI — https://forge.sabini.ch/docs. Ключик — https://forge.sabini.ch/assistant/. Состояние — /health/ready. Исходное описание работ — PM-HANDOFF.md, исходники приложения и миграции извлечены из исполняемого образа в image-source.tar.gz, контрольная сумма — IMAGE-SOURCE-SHA256. Токен аналитики хранится в secrets/analytics, серверный токен коммерческих событий — в secrets/orders. Передавать их только уполномоченным лицам по закрытому каналу.

Команды из /opt/forge-infra — docker compose ps softline-preview, docker compose logs --tail=50 softline-preview. База softline_preview отдельна от базы search. Откат маршрута при неизменившейся конфигурации — сверить актуальный nginx/nginx.conf с версией кандидата в каталоге выпуска, проверить nginx.rollback.conf, восстановить его содержимое в тот же inode и выполнить docker compose exec -T nginx nginx -t и docker compose exec -T nginx nginx -s reload. После успешного отката снять маркер active в каталоге выпуска. Процедура сохраняет работающими PostgreSQL и ассистента. Перед следующей выкладкой перечитать AGENTS.md и ITERATIONS.md.
MD
