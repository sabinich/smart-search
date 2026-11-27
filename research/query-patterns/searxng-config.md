# Конфигурация локального SearXNG

Поднят в Podman для замеров выдачи. Адрес: `http://127.0.0.1:8899`.

## Как запустить

```bash
podman pull docker.io/searxng/searxng:latest
podman rm -f local-searx 2>/dev/null || true
podman run -d --name local-searx -p 127.0.0.1:8899:8080 \
  --add-host html.duckduckgo.com:40.114.177.156 \
  --add-host duckduckgo.com:40.114.177.156 \
  --add-host noai.duckduckgo.com:40.114.177.156 \
  --add-host lite.duckduckgo.com:40.114.177.156 \
  --add-host links.duckduckgo.com:48.222.183.128 \
  -v /Users/sabinich/.hermes/cache/scratch/searx-config/full-settings.yml:/etc/searxng/settings.yml:ro,Z \
  docker.io/searxng/searxng:latest
```

`full-settings.yml` — полный дефолтный конфиг образа (`podman cp local-searx:/usr/local/searxng/searx/settings.yml ...`) с точечными правками:

- `search.formats`: добавлен `json`;
- `server.secret_key`, `bind_address: 0.0.0.0`, `port: 8080`, `limiter: false`;
- `outgoing.request_timeout: 8.0`;
- `bing`, `yandex`, `duckduckgo web` переведены из `disabled: true` в `disabled: false`;
- у `yandex` заданы `base_url_web: https://yandex.ru/search/site/` и `base_url_images: https://yandex.ru/images/search`.

**Важно:** писать свой минимальный `settings.yml` нельзя — падает `KeyError: 'default_doi_resolver'` и `/search` отдаёт 500.

## Движки: что реально работает (проверено 2026-11-27)

| Движок | Состояние | Комментарий |
|---|---|---|
| `google cse` | включался, но IP забанен | `Suspended: too many requests`; бан переживает рестарт контейнера |
| `yandex` | **работает** | после замены `yandex.com` → `yandex.ru`; по запросу `магазин софтлайн` дал `store.softline.ru` на поз. 1 и 3 |
| `bing` | включается, отдаёт Results, но бесполезен для ru | гео-IP determines рынок bg-BG: «Верига магазини ЗОРА», eMAG.bg. При принудительном `mkt=ru` / `mkt=ru-RU` выдача пустая (0 `b_algo`) |
| `duckduckgo` | недоступен | с хоста уходит в IPv6-timeout; после `--add-host` на IPv4 сначала CAPTCHA, затем снова timeout — блок/рейт-лимит по IP |
| `duckduckgo web` | недоступен | те же симптомы |

Проверка одного движка:

```bash
curl -s 'http://127.0.0.1:8899/search?q=<query>&format=json&language=ru&engines=yandex'
```

Проверка всех сразу:

```bash
curl -s 'http://127.0.0.1:8899/search?q=%D0%BC%D0%B0%D0%B3%D0%B0%D0%B7%D0%B8%D0%BD%20%D1%81%D0%BE%D1%84%D1%82%D0%BB%D0%B0%D0%B9%D0%BD&format=json&language=ru'
# 38 результатов: google cse 17, yandex 11, bing 10; store.softline.ru на 12 позициях
```

## Подводные камни, найденные при добавлении движков

- В образе лежат `.pyc` с unchecked-hash: правка исходника `bing.py` **не** влияет на выполняемый код (`inspect.getsource()` показывает новый текст, а `request()` собирает старый URL). Обход — новый модуль с уникальным именем. Патч всё равно не помог: Bing с `mkt=ru` отдаёт пустую выдачу с этого IP.
- `region` в настройках движка принимается только если он есть в `engine_traits.json`; `region: ru` выпадает с `ValueError: region: 'ru' not supported`, `region: ru-RU` — ок.
- botdetection ругается на отсутствие `X-Forwarded-For` при прямом localhost-запросе — поиск от этого не ломается.
