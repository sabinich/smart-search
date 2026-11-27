# MCP-сервер каталога

В приложение поиска встроен MCP-сервер на базе MCP Python SDK 2.x. Он использует тот же пул PostgreSQL, локальную модель `multilingual-e5-small` и ранжирование, что и HTTP API. Отдельного процесса и отдельного порта нет: MCP живет по адресу `/mcp` внутри `searchapp.api:app_factory`.

## Инструменты

| Инструмент | Что делает |
|---|---|
| `search_catalog` | Ранжированный поиск с фильтрами `vendor`, `category_id`, `license_type`, `kind`, `available`. Принимает ответ покупателя в поле `answer`. Возвращает карточки, альтернативы и исход подбора по тем же правилам, что и виджет. Запрос агента не учитывается в покупательской воронке. |
| `get_offer` | Возвращает опубликованные факты по одному `offer_id`. |
| `suggest_catalog` | Автокомплит по короткому запросу, те же правила, что у виджета. |

Ресурс `catalog://llms-full` отдает `searchapp/llms-full.txt` с карточками товара в Markdown. Файл лежит внутри пакета, поэтому попадает в образ при source-only выкладке.

## Конфигурация клиента

Транспорт - streamable HTTP, без серверных сессий (`stateless_http=True`), поэтому за nginx не нужна привязка клиента к одному бэкенду.

```json
{
  "mcpServers": {
    "softline": {
      "type": "http",
      "url": "https://forge.sabini.ch/mcp"
    }
  }
}
```

Если витрина публикует поиск под префиксом `/search/`, используйте `https://forge.sabini.ch/search/mcp`. Текущий edge nginx проксирует корень на `softline-preview:8955`, поэтому дополнительный `location` не требуется. Защита от DNS rebinding включена: задайте `SOFTLINE_MCP_HOST=forge.sabini.ch` в окружении сервиса, чтобы Host и Origin совпадали с публичным доменом. MCP-приложение смонтировано последним маршрутом `/`, поэтому ранее объявленные FastAPI-маршруты, включая главную, остаются доступными.

## Проверка

```bash
.venv/bin/python -m searchapp.mcp_cli check
.venv/bin/python -m searchapp.mcp_cli llms 50
.venv/bin/python -m pytest -q tests/test_mcp_server.py
```

`check` не обращается к базе: он показывает адрес endpoint, наличие `llms-full.txt` и факт заданного DSN. Полный сервер поднимается командой `python -m searchapp.mcp_cli serve` или прежним `uvicorn searchapp.api:app_factory --factory`.

## Ограничения

Endpoint не проверяет авторизацию: как и HTTP API поиска, он предполагает, что доступ к `forge.sabini.ch` закрыт на уровне инфраструктуры. Для публичного доступа добавьте отдельный `location /mcp/` с авторизацией или ограничением по IP. Инструменты только читают данные; изменение каталога и корзины через MCP не предусмотрено.
