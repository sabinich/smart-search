# Ansible provisioning

Плейбук поднимает на `forge.sabini.ch` Docker Engine с `docker compose` v2 и fail2ban, затем добавляет публичные SSH-ключи в `authorized_keys` пользователя `root` через блок с маркерами. Приватные ключи в репозитории отсутствуют.

Запуск с машины оператора:

```sh
cd ansible
python3 -m venv .venv
.venv/bin/pip install ansible-core
.venv/bin/ansible-playbook site.yml
```

Проверка после запуска:

```sh
ssh root@forge.sabini.ch 'docker compose version; fail2ban-client status sshd'
```

Ansible подключается как `root` по ключу. Секреты в плейбуке не хранятся.
