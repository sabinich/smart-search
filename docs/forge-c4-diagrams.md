# C4-диаграммы forge.sabini.ch / smart-search

Исходный код диаграмм: [forge-c4-architecture.puml](forge-c4-architecture.puml) (PlantUML + C4-PlantUML stdlib).
Картинки отрендерены через Kroki: SVG — вектор, PNG — для просмотра в браузере и встраивания в Markdown.

Источник данных поиска: `https://store.softline.ru/https-sitemap.xml` (15 дочерних sitemap: vendors, families, hardwareProducts, softwareProducts-1..8, offers, categories, blog, frontPages).

> Прямого парсера sitemap в образе `softline-preview` нет: контур сбора показан как требуемый источник. Действующий импорт каталога — YML XML / CSV / JSONL с проверкой SHA-256.

## L1. Контекст системы

![Контекст системы](forge-c4-L1-context.png)

[SVG](forge-c4-L1-context.svg)

## L2. Контейнеры

![Контейнеры forge.sabini.ch](forge-c4-L2-containers.png)

[SVG](forge-c4-L2-containers.svg)

## L3. Компоненты поиска (модули `searchapp/`)

![Компоненты поиска](forge-c4-L3-search-components.png)

[SVG](forge-c4-L3-search-components.svg)

## L3. Контур поставки каталога: sitemap → индекс

![Контур поставки данных](forge-c4-L3-ingest.png)

[SVG](forge-c4-L3-ingest.svg)

## L4. Таблицы и модели

23 таблицы, 3 view и 1 materialized view из миграций `001..022`; модели E5, GigaAM, внешняя LLM и Pydantic DTO.

![Таблицы и модели](forge-c4-L4-data-models.png)

[SVG](forge-c4-L4-data-models.svg)
