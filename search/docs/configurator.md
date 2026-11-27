# Конфигуратор комплекта сервера и ПО

Страница `/configure` принимает текст ТЗ, показывает извлечённые фрагменты и даёт отредактировать параметры. После подтверждения появляются до трёх вариантов с точными артикулами. Позиции можно заменить и повторно проверить. Суммы отражают известные цены и рассчитанные количества в текущем снимке. Позиции с неизвестной ценой или количеством отмечены отдельно.

## Подключение и API

В основном приложении подключается `app.include_router(configurator.router)`. Страница обслуживается самим роутером. Файлы `/static/configurator.js` и `/static/configurator.css` доступны через существующий статический маршрут. Чтение использует `request.app.state.pool`, `request.app.state.settings` и текущие таблицы каталога, поля проекции 019 и опубликованные связи. Дополнительных настроек и зависимостей для роутера нет.

| Маршрут | JSON запроса | Результат |
|---|---|---|
| `POST /api/configurator/extract` | `text` до 10 000 символов | `requirements`, `evidence`, `unresolved` |
| `POST /api/configurator/variants` | `requirements`, необязательный `selection` | `variants`, `options` для замены |
| `POST /api/configurator/validate` | `requirements`, `selection` | `variant` с проверками, ценами и возможностью передачи КП |
| `POST /api/configurator/share` | `requirements`, `selection` | `token`, `path` для HTTPS-ссылки витрины |
| `POST /api/configurator/resolve` | `token` | `requirements`, заново проверенный `variant`, `options` |

Ссылка содержит фрагмент `#share=v1.…` с идентификаторами выбранных позиций и типизированными параметрами проверки. В неё входят выбранные покупателем числовые требования. Исходный текст, цитаты, введённый артикул, цены и результаты проверок остаются вне ссылки. При открытии выполняется запрос к текущему каталогу. Браузер создаёт ссылку на своём HTTPS-адресе. Черновик КП копируется вручную, ссылка ведёт на публичный вход для бизнеса. При конфликте или недоступной выбранной позиции передача скрывается. [Softline B2B](https://store.softline.ru/b2b/)

## Доказательства и допущения

- В полном локальном снимке 136 040 позиций. В наличии 21 позиция в Rack-серверах и одна в микросерверах. Две карточки рабочих станций в серверной ветке исключены по типу позиции. ОС и бэкап подбираются из соответствующих веток. Поля SKU используются с правилами происхождения фактов. Тематические связи между семействами оставляют совместимость открытой.
- Установленная память, номинальный объём дисков, высота и архитектура проверяются по точному артикулу и документированным спецификациям применимой модели. Максимум платформы и номинал дисков не подтверждают установленную RAM или полезную ёмкость RAID. Для уже установленного оборудования параметры комплектации требуют подтверждения покупателя.
- Подтверждённый пример использует INFERIT RS108 R1G3D32, `542031` / `IFS 00886`, и РЕД ОС 8 Standard, `499417` / `REDOS-SRV-STD-UP0-1YE-0126`. Сертификат INFERIT и РЕД СОФТ от 19.06.2024 охватывает совпадающий шаблон модели с РЕД ОС 8. Для выпуска ПО используется запись поставщика по тому же артикулу. Расчёт РЕД ОС идёт по числу подтверждённых инсталляций. [INFERIT и сертификат](https://inferit.com/catalog/servery/1u/inferit-server-rs-108r1g3d32), [Intel Xeon Silver 4314](https://www.intel.com/content/www/us/en/products/sku/215269/intel-xeon-silver-4314-processor-24m-cache-2-40-ghz/specifications.html), [Карточка Softline](https://store.softline.ru/redsoft/redos-srv-std-up0-1ye-0825-499417/), [Выпуск у поставщика](https://www.xcom-shop.ru/red_os_standartnaya_redaktsiya_konfigyratsiya_server_vklyuchaet_1_god_garantii_yroven_obnovleniya_nachalnyy_1271189.html), [Лицензирование РЕД ОС](https://redos.red-soft.ru/product/red-os/)
- Для Windows Server 2025 Standard или Datacenter доступен расчёт по физическим ядрам при явной схеме и исходных данных. Расчёт не подтверждает покупку пакетов, CAL или RDS CAL. В локальном снимке нет базового артикула Windows Server 2025. Платформенная поддержка по матрице производителя показывается отдельной проверкой. [Microsoft](https://www.microsoft.com/licensing/guidance/Windows-Server-2025), [Supermicro SYS-621P-TRT](https://www.supermicro.com/en/products/system/mainstream/2u/sys-621p-trt), [Supermicro SYS-621P-TR](https://www.supermicro.com/en/products/system/Mainstream/2U/SYS-621P-TR)
- Разбор ТЗ использует правила. Объём без оператора предлагается как минимум, его можно отредактировать. Диапазоны со сложными альтернативами, незнакомые ОС, условия RAID, RPO/RTO, точная схема бэкапа, поддержка и специальные лицензионные исключения остаются на уточнение. Наличие на складе, условия и стоимость КП подтверждает менеджер.
- У DNS проверены слоты, выбор с фильтром совместимости, сохранение между режимами и объяснения на странице сборки. Отсюда взяты замена по слоту и явные причины. Передача комплекта у Softline идёт через черновик КП. [Конфигуратор DNS](https://www.dns-shop.ru/configurator/), [Описание и экраны Клуба DNS](https://club.dns-shop.ru/digest/148828-konfigurator-sborki-komputera-vernulsya-na-otdelnuu-stranitsu-na/), [Пример сборки DNS с предупреждениями](https://www.dns-shop.ru/user-pc/configuration/be9d6abcadf824a9/)

## Проверка на локальном снимке

Выполнить из каталога `search`, используя Python и Playwright проекта. Полный локальный API с подключённым роутером должен быть доступен на указанном порту. Сценарий принимает HTTP и HTTPS. Для ветки ссылки в браузере нужен HTTPS.

```bash
python -m pytest -q tests/test_configurator.py
python scripts/smoke_configurator.py http://127.0.0.1:8163
NODE_PATH=/path/to/node_modules node scripts/smoke_configurator_browser.cjs https://127.0.0.1:8163
```

Для самоподписанного сертификата передайте HTTP-сценарию `--ca-file` и HTTPS-адрес. Браузерный сценарий проверяет форму, повторную проверку, замену позиции, черновик КП и открытие ссылки на мобильной ширине. HTTP-сценарий проверяет реальный двухпозиционный комплект, конфликт по известным значениям, отсутствие лицензии Windows, ручные условия бэкапа и замену дополнения. Тесты моделируют изменение цены, снятие с продажи и удаление артикула без записи в рабочую БД.

Локальный помощник запускает полный HTTP-preview из корня `softline-local`.

```bash
PYTHONPATH="$PWD/.runtime/forge-release/mcp-site" test_catalog_db=softline_release_1128 \
  bash .runtime/forge-release/serve-strict-snapshot "$PWD/.runtime/forge-release/github/search" 8163 \
  .venv/bin/python .runtime/forge-release/github/search/scripts/smoke_configurator.py http://127.0.0.1:8163
```

Для проверки HTTPS-ссылок запустите `searchapp.api:app_factory` с `--factory`, `--ssl-keyfile` и `--ssl-certfile` у Uvicorn или используйте HTTPS-адрес локального прокси.
