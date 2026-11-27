# Ansible provisioning

Подробная точка входа по инфраструктуре `forge.sabini.ch`. Корневой `AGENTS.md` оставлен коротким и ссылает сюда. Хронология изменений в `docs/ITERATIONS.md`.

## Ansible

Ansible установлен на машине оператора в отдельном venv: `~/.hermes/cache/scratch/smart-search/forge-infra/.venv`, ansible-core 2.15.13. На сервере Ansible не установлен: плейбуки выполняются по SSH как `root` с `ansible_python_interpreter=/usr/bin/python3`. Инвентори и конфиг лежат рядом, в этой папке.

```sh
cd ansible
python3 -m venv .venv
.venv/bin/pip install ansible-core
.venv/bin/ansible-playbook site.yml
```

`site.yml` ставит Docker Engine с `docker compose` v2, fail2ban и раскладывает публичные SSH-ключи в `authorized_keys` пользователя `root` через блок с маркерами. Приватных ключей в репозитории нет.

## Edge nginx

Итерация 2 подняла edge reverse proxy для домена `forge.sabini.ch`:

- `forge-nginx` на образе `nginx:1.27-alpine` единственный публичный контейнер, слушает 80 и 443. Внутренняя заглушка `forge-placeholder` на nginx:80 живет в сети `app`, порты на хост не публикует.
- Сети Docker: `edge` для nginx и certbot с выходом в интернет, `app` с `internal: true` для внутренних сервисов.
- Сначала записывается bootstrap-конфиг nginx только с HTTP и webroot `/.well-known/acme-challenge/`, затем выполняется `docker compose --profile certbot run --rm certbot`, после успешного выпуска сертификата записывается HTTPS-конфиг и nginx перезапускается.
- HTTP `/` отдает 301 на HTTPS. HTTPS проксирует `/` на `http://placeholder:80`, пока не развернуто приложение.
- Сертификат выдан Let's Encrypt для `forge.sabini.ch`, действует до 24 февраля 2027 года. Продление делает `/opt/forge-infra/renew-certs.sh` по cron в 03:30 и 15:30.
- Проверка: `curl http://forge.sabini.ch/` возвращает 301, `curl https://forge.sabini.ch/` возвращает 200, `certbot renew --dry-run` проходит, `ss -tlnp` показывает только 22, 80 и 443.
Ansible-настройка edge лежит в `edge.yml` и использует шаблоны из `edge/templates/`. Плейбук проверяет наличие сертификата, при отсутствии временно включает bootstrap-конфиг с ACME webroot, вызывает certbot, затем пишет HTTPS-конфиг и обновляет cron. Скрипт `/opt/forge-infra/renew-certs.sh` хранится здесь же в `files/renew-certs.sh`.

```sh
cd ansible
.venv/bin/ansible-playbook edge.yml
```

## PostgreSQL

`postgres.yml` поднимает `pgvector/pgvector:pg17` во внутренней сети `app`, создает базу `search`, расширения `vector` и `pg_trgm`, базовую схему, SQL-функции нормализации, загружает синонимы и 10 mock-SKU. Пароль создается на сервере только если `/opt/forge-infra/.env` отсутствует, в репозитории секретов нет.

```sh
cd ansible
.venv/bin/ansible-playbook postgres.yml
.venv/bin/ansible-playbook postgres.yml --tags postgres
```

Состояние после прогона: 10 товаров в `catalog.products`, 1240 строк в `search.synonyms`, функций `search.normalize_query()` и `search.expand_query()` на месте. Проверка:

```sh
docker compose -f /opt/forge-infra/docker-compose.yml exec -T postgres \
  psql -U search -d search -tAc "SELECT count(*) FROM catalog.products"
```

Ожидается `10`.

## Ассистент Ключик

`assistant.yml` разворачивает пиксельного ассистента как внутренний контейнер `forge-assistant` на `nginx:1.27-alpine`. Контейнер не публикует порты на хост, доступ идет через маршрут `/assistant/` на edge nginx. Исходники лежат в каталоге `assistant/` этого репозитория и являются опциональной частью продукта.

```sh
cd ansible
.venv/bin/ansible-playbook assistant.yml
.venv/bin/ansible-playbook assistant.yml --tags assistant
```

Плейбук пишет общий `docker-compose.yml`, HTTPS-конфиг nginx, поднимает контейнер, перезапускает edge и проверяет два адреса. Демо: `https://forge.sabini.ch/assistant/`. Модуль: `https://forge.sabini.ch/assistant/pixel-assistant.js`.

Основное приложение поиска пока не подключено. Когда оно появится, страница должна подключить `<pixel-assistant>` и передать ему адрес сервиса подсказок.

## Проверка сервера

```sh
ssh root@forge.sabini.ch 'docker compose version; fail2ban-client status sshd'
```

Ansible подключается как `root` по ключу. Секреты в плейбуке не хранятся.

[Поставка поискового каталога на Forge](search-preview/README.md)
