# Интеграция с витриной

## Запрос и выдача

У запущенного приложения схема доступна по `/openapi.json`, интерактивная документация — по `/docs`. Пути HTTP ниже даны относительно корня API-сервиса. Если прокси публикует приложение под префиксом, открывайте витрину по адресу с завершающим слешем, например `/search/`. Встроенные HTML используют относительные пути.

| Метод и путь | Контракт |
|---|---|
| `GET /health/live`, `GET /health/ready` | Первая проверка отвечает за процесс. Вторая проверяет миграции и наличие доступных документов, возвращает также признаки готовности семантического и товарного индексов. |
| `POST /api/v1/suggestions` | Принимает `query` до 96 символов и текущие `filters`. Возвращает `suggestions`. Для простого клиента есть `GET /api/v1/suggestions?q=…&kind=hardware`. |
| `POST /api/v1/search` | Принимает `query` до 240 символов, `limit` от 4 до 40 (по умолчанию 8) и `filters`. При уточнении передайте исходный запрос, прежние фильтры, `answer` до 160 символов и `previous_search_id` предыдущего ответа. |
| `POST /api/v1/families/{family_id}/offers` | Принимает исходные `query`, `filters`, при наличии `answer`, `search_id`, локальные `refinements`, `offset` и `limit` от 1 до 24. Для предложений по запросу сохраните `inventory: "quote"`. |
| `GET /api/v1/offers/{offer_id}/facts` | Возвращает свойства SKU, исходные параметры и их единицы, источник, хеш снимка и предупреждения о качестве. Для неизвестного ID ответ 404. |

Проверка на [демонстрационном каталоге](../examples/catalog.xml) после запуска сервиса:

```bash
curl -fsS http://127.0.0.1:8955/health/ready
curl -fsS http://127.0.0.1:8955/api/v1/search -H 'Content-Type: application/json' \
  -d '{"query":"DEMO-K45","filters":{"kind":"hardware","available":true},"limit":4,"assist":false}'
curl -fsS http://127.0.0.1:8955/api/v1/offers/demo-key/facts
```

Основные карточки находятся в `primary`. Верхние позиции выводите в порядке `top_four`. Каждая ссылка указывает `result_group`, `position` с единицы и `offer_id`. При `clarify` или `no_match` используйте переданные `guidance` и варианты ответа, если они есть. Выдача может содержать меньше четырёх карточек. Отдельно сохраняйте `alternatives`, `complements` и `bought_together`. Для `inventory: "quote"` показывайте запрос цены.

Фильтры `vendor`, `category_id`, `edition`, `license_type`, `platform`, `duration` и `organization_type` принимают одно значение или список. Между значениями одного поля действует ИЛИ, между полями — И. Есть одиночные `kind`, `available`, `min_price` и `max_price`. Ценовые границы заданы в рублях. Выбранная категория включает подкатегории.

## Виджет и чат магазина

Для страницы с API на том же origin достаточно контейнера и скрипта. Если поиск доступен под префиксом, явно укажите базу API.

```html
<div id="catalog-search"></div>
<script defer src="/search/static/widget.js" data-target="#catalog-search" data-api="/search/api/v1"></script>
```

Скрипт загружает CSS рядом с собой. Для отдельного origin укажите абсолютный `data-api`, добавьте origin витрины в `SOFTLINE_ALLOWED_ORIGINS` и разрешите ресурсы в CSP страницы. Фильтры можно передать событием `softline:filters` на контейнере с `detail: { filters }`.

Пример ниже подключает Ключика к существующей кнопке магазина `#manager-chat`. Здесь поиск расположен в корне. Этот фрагмент использует браузерный тест адаптера.

```html
<div id="catalog-search"></div>
<pixel-assistant id="keychik" chat-selector="#manager-chat"></pixel-assistant>
<script type="module" src="/assistant/pixel-assistant.js"></script>
<script defer src="/static/widget.js" data-target="#catalog-search"
        data-assistant-target="#keychik"></script>
```

Отдавайте из [каталога ассистента](../../assistant/) четыре модуля рядом друг с другом — `pixel-assistant.js`, `assistant-art.js`, `assistant-brain.js` и `secret-reward.js`. При строгой CSP разрешите стиль компонента в Shadow DOM хешем соответствующей версии. Адаптер отправляет отменяемое событие `softline:assistant-request` с `{query, filters}` и вызывает `openChat()`. Витрина может обработать событие и вызвать `preventDefault()`. Демонстрационный промокод Ключика хранится в браузере. Решение о скидке принимает сервер магазина.

## Атрибуция и доступ

Обычный поиск возвращает `search_id` и `event_tracking`. При включённой атрибуции передавайте при клике исходные ID предложения, группу и позицию. Виджет отдаёт контекст выбора в событии `softline:selection`. Браузерные события принимает `POST /api/v1/events`.

Отчёты `/api/v1/analytics/*` читаются с `Authorization: Bearer …` и ключом из `SOFTLINE_ANALYTICS_TOKEN_FILE`. Панель находится по `/analytics`. Запись заказов, строк заказа и отзывов выполняет сервер магазина отдельным ключом из `SOFTLINE_ORDERS_TOKEN_FILE` через POST на `/api/v1/analytics/orders`, `order-lines` и `reviews` соответственно. Передавайте стабильный идентификатор события для безопасного повтора. Ключи хранятся вне клиентского JavaScript.
