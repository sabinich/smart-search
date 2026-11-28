# Умный поиск по каталогу

Предпросмотр для интеграции с витриной. FastAPI принимает запрос покупателя, применяет фильтры к предложениям PostgreSQL и возвращает карточки, варианты лицензий или уточняющий вопрос. Стартовая страница и панель аналитики входят в приложение. Ограничения текущей версии и результаты контрольных прогонов приведены в [статусе поставки](../docs/preview-status.md). Правила отбора и оценки собраны в [практиках каталожного поиска](docs/catalog-search-practices.md).

## Демо на трёх синтетических предложениях

Команды выполняются из `search/` на Linux x86-64. Нужны Python 3.12, uv и Docker Compose. Установка зависимостей требует доступа к индексам пакетов либо заранее заполненного кеша. Compose поднимает отдельный PostgreSQL 17 с pgvector на loopback. Команда демо импортирует полный снимок источника `softline`. Для примера используйте выделенную базу.

```bash
umask 077
mkdir -p .local
cp -n .env.example .env
for key in db-password analytics-token orders-token; do
  if [ ! -s ".local/$key" ]; then
    python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > ".local/$key"
  fi
done
unset SOFTLINE_DSN
set -a
. ./.env
set +a
uv venv --python 3.12
uv pip sync requirements-cpu.txt --index https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
docker compose up -d --wait db
.venv/bin/python -m searchapp.cli migrate
.venv/bin/python -m searchapp.cli import examples/catalog.xml
.venv/bin/python -m scripts.audit_catalog --feed examples/catalog.xml
.venv/bin/python -m uvicorn searchapp.api:app_factory --factory --host 127.0.0.1 --port 8955 --no-access-log
```

Откройте [локальную витрину](http://127.0.0.1:8955/) и введите `DEMO-K45`. Первой карточкой должна стать «Клавиатура Пример К45» за 2 400 ₽. В фикстуре также есть семейство редактора с двумя сроками лицензии. Адреса карточек синтетические. Для остановки API нажмите Ctrl+C, затем выполните `docker compose stop db`.

## Пополнение действующего каталога

На Forge команда `/opt/forge-infra/catalog-refresh/catalog_load.py batch.xml` добавляет и обновляет переданные позиции. По умолчанию сохраняются остальные SKU магазина. При изменении только цены текущий вектор сохраняется. Поддерживаются также HTTPS, CSV, JSONL и gzip. Пробный запуск с `--check` показывает изменения и откатывает транзакцию. Для полной замены фида одного источника используется явный `--mode snapshot`. [Руководство оператора](docs/catalog-refresh-forge.md)

## Семантический индекс и сборка образа

Демо работает с текстовым индексом. Для гибридного поиска остановите API, получите закреплённую версию multilingual-e5-small и постройте векторы в той же базе. Затем запустите API из этого окружения. Для последующих запусков укажите путь к модели в `.env`.

```bash
export SOFTLINE_MODEL_PATH=.local/model/e5-small
.venv/bin/python scripts/fetch_model.py "$SOFTLINE_MODEL_PATH"
.venv/bin/python scripts/fetch_model.py --verify-only "$SOFTLINE_MODEL_PATH"
.venv/bin/python -m searchapp.cli embed --device cpu --batch-size 32
.venv/bin/python -m searchapp.cli status
```

Для сборки контейнера из CPU lock выполните `bash deploy/forge/build.sh smart-search:catalog-preview`. Скрипт готовит временный контекст из зависимостей, приложения и миграций. Образ запускает API на порту 8955 от UID 65532. При запуске в контейнере задайте доступный из него PostgreSQL через `SOFTLINE_DSN` или параметры `SOFTLINE_DB_*`. Файлы секретов и каталог модели монтируются отдельно с правами чтения для процесса.

## MCP-сервер

Тот же процесс обслуживает MCP по адресу `/mcp`: три инструмента для поиска, карточки SKU и автокомплит. Публичный `/llms.txt` - указатель для агентов, `/llms-full.txt` обновляется раз в сутки из PostgreSQL и содержит акционные товары и по 10 карточек из каждой категории. Страница `/ai` содержит копируемые конфигурации для агентов и второй вход через Ключика. Конфигурация клиента, квоты и проверки описаны в [docs/mcp.md](docs/mcp.md). Быстрая проверка без базы: `python -m searchapp.mcp_cli check`.

## Проверки

В активированном окружении демо выполните команды ниже. Тесты с PostgreSQL используют временные схемы в тестовой базе. Переменные DSN в примере указывают на выделенную базу демо. Без них pytest пропускает проверки с БД.

```bash
uv pip install pytest==9.1.1
export GRAPH_TEST_DSN="$(.venv/bin/python -c 'from searchapp.config import Settings; print(Settings.from_env().dsn)')"
export ANALYTICS_TEST_DSN="$GRAPH_TEST_DSN" PROJECTION_TEST_DSN="$GRAPH_TEST_DSN"
.venv/bin/python -m pytest -q tests
```

Браузерные тесты работают с синтетическими HTTP-ответами. Для них нужны Node.js, npm и Chromium Playwright. Если совместимый Chromium уже установлен, можно задать `PLAYWRIGHT_CHROMIUM_EXECUTABLE`. Команды ниже изолируют зависимости браузера в каталоге демо.

```bash
npm install --prefix .local/browser --no-package-lock playwright@1.66.0-alpha-2026-11-18
.local/browser/node_modules/.bin/playwright install chromium
NODE_PATH="$PWD/.local/browser/node_modules" node --test tests/evaluation/*.cjs
```

Контракты API, пример подключения Ключика и события витрины описаны в [руководстве интеграции](docs/integration.md).
