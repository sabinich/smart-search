"""Generate Softline Store llms.txt and its daily llms-full.txt from PostgreSQL."""
from __future__ import annotations

import os
from datetime import datetime, timezone
from html import unescape
from pathlib import Path

from .feed import description_text

STORE_LLMS_DIR = Path(os.getenv("SOFTLINE_LLMS_DIR", "/opt/forge-infra/llms"))

PROMOS = (
    ("Astra Linux для компаний до 500 сотрудников",
     "https://store.softline.ru/specials/detail/astra-linux-dlya-kompanij-do-500-sotrudnikov/",
     "25 авг - 28 дек", ("Группа Астра", "Astra", "Астра")),
    ("Миграция на PRO32 со скидкой 40%",
     "https://store.softline.ru/specials/detail/migraciya-na-pro32-so-skidkoj-40/",
     "11 авг - 27 дек", ("PRO32",)),
    ("Скидка на межсетевой экран Ideco NGFW Novum",
     "https://store.softline.ru/specials/detail/skidka-na-mezhsetevoj-ekran-ideco/",
     "26 ноя - 28 дек", ("Ideco",)),
    ("Распродажа остатков Content AI",
     "https://store.softline.ru/specials/detail/rasprodaza-ostatkov-content-ai/",
     "26 июн - 28 дек", ("Content AI",)),
    ("Новая персональная лицензия nanoCAD",
     "https://store.softline.ru/specials/detail/novaia-personalnaia-licenziia-nanocad-rabotaite-otkuda-ugodno/",
     "19 фев - 27 дек", ("Нанософт Разработка", "nanoCAD")),
    ("-50% на бессрочные лицензии PDFelement",
     "https://store.softline.ru/specials/detail/50-na-bessrochnye-licenzii-pdfelement/",
     "15 мая - 27 дек", ("Wondershare", "PDFelement")),
    ("50% скидка на UserGate NGFW С100",
     "https://store.softline.ru/specials/detail/50-skidka-na-usergate-ngfw-s100/",
     "1 апр - 31 дек", ("UserGate",)),
    ("Переход на Dr.Web со скидкой 50%",
     "https://store.softline.ru/specials/detail/perekhod-na-dr-web-so-skidkoj-50/",
     "10 мар - 31 дек", ("Dr.Web",)),
    ("Скидки 30% для медицинских учреждений",
     "https://store.softline.ru/specials/detail/laboratoriya-kasperskogo-skidki-30-dlya-medicinskih-uchrezhdenij/",
     "до 31 дек 2026", ("Лаборатория Касперского", "Касперск", "Kaspersky")),
)

_PROMO_SQL = """
-- store-llms-promo
SELECT o.offer_id,o.title,o.vendor,o.price,o.currency,o.available,o.license_type,
       o.duration,o.platform,o.url,o.description,
       rc.name AS root_name
FROM catalog_offers o
JOIN catalog_categories c ON c.category_id=o.category_id
JOIN catalog_categories rc ON rc.category_id=c.root_id
WHERE o.available AND o.price>0 AND o.quality_status IS NOT NULL
  AND (o.title ILIKE ANY(%(patterns)s) OR o.vendor ILIKE ANY(%(patterns)s))
ORDER BY (o.vendor ILIKE ANY(%(patterns)s)) DESC, o.offer_id
LIMIT %(limit)s
"""

_CATEGORY_SQL = """
-- store-llms-category
WITH ranked AS (
  SELECT o.offer_id,o.title,o.vendor,o.price,o.currency,o.available,o.license_type,
         o.duration,o.platform,o.url,o.description,rc.name AS root_name,
         row_number() OVER (PARTITION BY c.root_id ORDER BY o.offer_id) AS rn
  FROM catalog_offers o
  JOIN catalog_categories c ON c.category_id=o.category_id
  JOIN catalog_categories rc ON rc.category_id=c.root_id
  WHERE o.available AND o.price>0 AND o.quality_status IS NOT NULL
)
SELECT * FROM ranked WHERE rn <= %(limit)s ORDER BY root_name, rn
"""


def render_store_llms_txt() -> str:
    return """# Softline Store

> Официальный интернет-магазин программного обеспечения и электроники Softline. Этот файл - короткий указатель для агентов. Полные карточки лежат по ссылке llms-full и обновляются ежедневно.

## Agent access

- [MCP endpoint](https://forge.sabini.ch/mcp): streamable HTTP, инструменты `search_catalog`, `get_offer`, `suggest_catalog`, ресурс `catalog://llms-full`.
- [AI connection page](https://forge.sabini.ch/ai): готовые конфигурации для Hermes, Claude Code, Claude Desktop, ChatGPT и Cursor.
- [Full product cards](https://forge.sabini.ch/llms-full.txt): акционные товары и по 10 карточек из каждой категории каталога.
- [Smart search](https://forge.sabini.ch/): поиск по каталогу с подсказками и уточняющими вопросами.

## Store

- [Catalog](https://store.softline.ru/catalog/)
- [Special offers](https://store.softline.ru/specials/)
- [Business customers](https://store.softline.ru/b2b/)
- [Blog](https://store.softline.ru/blog/)
- [Contacts](https://store.softline.ru/contacts)

Optional: [previous store summary](https://store.softline.ru/llms.txt).
"""


def _clean(value: object, limit: int = 320) -> str:
    text = unescape(" ".join(description_text(str(value or "")).split()))
    return text[:limit]


def _card(row, seen: set[str]) -> list[str]:
    offer_id = str(row["offer_id"])
    if offer_id in seen:
        return []
    seen.add(offer_id)
    price = row["price"]
    return [
        f"- **offer_id:** {offer_id}",
        f"- **Название:** {row['title']}",
        f"- **Вендор:** {row['vendor']}",
        f"- **Категория:** {row['root_name']}",
        f"- **Лицензия:** {row['license_type'] or 'не указана'}",
        f"- **Срок:** {row['duration'] or 'не указан'}",
        f"- **Платформа:** {row['platform'] or 'не указана'}",
        f"- **Цена:** {price} {row['currency'] if price is not None else ''}".rstrip(),
        f"- **Наличие:** {'есть' if row['available'] else 'нет'}",
        f"- **Ссылка:** {row['url']}",
        f"- **Описание:** {_clean(row['description'])}",
        "",
    ]


def render_store_llms_full(conn, *, per_promo: int = 3, per_category: int = 10) -> str:
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        "# Softline Store - llms-full.txt",
        "",
        f"> Generated from the Forge PostgreSQL catalog at {generated}.",
        f"> Promotions: {len(PROMOS)} campaigns, up to {per_promo} cards each.",
        f"> Categories: up to {per_category} cards per root category.",
        "",
        "## Special offers",
        "",
    ]
    seen: set[str] = set()
    for title, url, period, keywords in PROMOS:
        patterns = [f"%{word}%" for word in keywords]
        rows = conn.execute(_PROMO_SQL, {"patterns": patterns, "limit": per_promo}).fetchall()
        lines.extend([f"### {title}", f"- **Период:** {period}", f"- **Акция:** {url}", ""])
        for row in rows:
            lines.extend(_card(row, seen))
        if not rows:
            lines.append("- В базе нет доступных предложений по этой акции.")
            lines.append("")

    lines.extend(["## Categories", ""])
    rows = conn.execute(_CATEGORY_SQL, {"limit": per_category}).fetchall()
    current = None
    for row in rows:
        root = row["root_name"]
        if root != current:
            lines.extend([f"### {root}", ""])
            current = root
        lines.extend(_card(row, seen))
    rendered = sum(1 for line in lines if line.startswith("- **offer_id:**"))
    lines.insert(4, f"> Cards rendered: {rendered}.")
    return "\n".join(lines)


def write_files(conn, directory: Path) -> dict[str, int | str]:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "llms.txt").write_text(render_store_llms_txt(), encoding="utf-8")
    full = render_store_llms_full(conn)
    (directory / "llms-full.txt").write_text(full, encoding="utf-8")
    return {
        "path": str(directory),
        "bytes": len(full.encode()),
        "cards": sum(1 for line in full.splitlines() if line.startswith("- **offer_id:**")),
    }
