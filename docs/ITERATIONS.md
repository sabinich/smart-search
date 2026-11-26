# История изменений репозитория smart-search

Полный журнал сервера ведется в `/opt/forge-infra/ITERATIONS.md`. Здесь фиксируются изменения, которые принесены через Ansible из этого репозитория.

## 2026-11-26T15:26:03Z, итерация 9: пиксельный ассистент Ключик

- Код ассистента вынесен в отдельный репозиторий `sabinich/pixel-assistant`. Элемент называется `<pixel-assistant>`, события получили префикс `assistant:`, глобальный фасад называется `PixelAssistant`.
- В Ansible добавлен плейбук `ansible/assistant.yml`. Он копирует исходники в `/opt/forge-infra/assistant`, перезаписывает общий `docker-compose.yml` и HTTPS-конфиг nginx, поднимает контейнер `forge-assistant` без портов на хосте и проверяет доступность демо и модуля.
- Маршрут публикации: `https://forge.sabini.ch/assistant/`. Модуль для встраивания: `https://forge.sabini.ch/assistant/pixel-assistant.js`.
- Проверка до выкладки: `ansible-playbook assistant.yml --syntax-check` проходит, локальный `node verify.mjs` проходит. Проверка после выкладки: оба `curl` возвращают 200.
- Следующий шаг: при запуске основного приложения поиска подключить `<pixel-assistant>` на страницу и передать ему адрес сервиса подсказок.

## 2026-11-26T15:56:49Z, итерация 10: ассистент внутри smart-search

- Исходники перенесены из отдельного репозитория `sabinich/pixel-assistant` в каталог `assistant/`. Ассистент стал опциональной частью продукта.
- Дубль `ansible/assistant/files/` удален. Плейбук `ansible/assistant.yml` читает файлы из `../assistant/` относительно своего каталога.
- Старый репозиторий заархивирован. Маршрут `https://forge.sabini.ch/assistant/` и контейнер `forge-assistant` сохранены.
- Проверка: плейбук перезапущен, оба URL возвращают 200.
