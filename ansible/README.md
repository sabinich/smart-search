# Ansible provisioning

Плейбук поднимает на `forge.sabini.ch` Docker Engine с `docker compose` v2 и fail2ban, затем добавляет публичные SSH-ключи в `authorized_keys` пользователя `root` через блок с маркерами. Приватные ключи в репозитории отсутствуют.

Запуск с машины оператора:

```sh
cd ansible
python3 -m venv .venv
.venv/bin/pip install ansible-core
.venv/bin/ansible-playbook site.yml
```

### PostgreSQL

Плейбук `postgres.yml` поднимает `pgvector/pgvector:pg17` во внутренней сети `app`, создает базу `search`, расширения `vector` и `pg_trgm`, базовую схему, SQL-функции нормализации, загружает синонимы и 10 mock-SKU. Пароль создается на сервере только если `/opt/forge-infra/.env` отсутствует, в репозитории секретов нет.

```sh
cd ansible
.venv/bin/ansible-playbook postgres.yml
.venv/bin/ansible-playbook postgres.yml --tags postgres
```

Проверка: `docker compose -f /opt/forge-infra/docker-compose.yml exec -T postgres psql -U search -d search -tAc "SELECT count(*) FROM catalog.products"`. Ожидается 10.

Проверка после запуска:

```sh
ssh root@forge.sabini.ch 'docker compose version; fail2ban-client status sshd'
```

Ansible подключается как `root` по ключу. Секреты в плейбуке не хранятся.
