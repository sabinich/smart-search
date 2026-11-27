"""Render a machine-readable product digest from the live catalog."""
from __future__ import annotations

from html import unescape

from .feed import description_text

_CARDS = """
SELECT o.offer_id, o.title, o.vendor, o.price, o.currency, o.available,
       o.license_type, o.duration, o.platform, o.url, o.description,
       c.name AS category, array_to_string(c.path, ' / ') AS category_path
FROM catalog_offers o JOIN catalog_categories c ON c.category_id = o.category_id
WHERE o.available AND o.price > 0 AND o.quality_status IS NOT NULL
ORDER BY o.offer_id
LIMIT %s
"""


def _clean(value: object, limit: int = 400) -> str:
    text = unescape(" ".join(description_text(str(value or "")).split()))
    return text[:limit]


def render_llms_full(conn, limit: int = 50) -> str:
    rows = conn.execute(_CARDS, (limit,)).fetchall()
    lines = [
        "# Softline Store - llms-full.txt",
        "",
        "> Machine-readable product cards generated from the live Forge catalog.",
        f"> Cards: {len(rows)}. Prices and availability are taken from the database.",
        "",
    ]
    for index, row in enumerate(rows, 1):
        price = row["price"]
        lines.extend([
            f"## {index}. {row['title']}",
            f"- **Артикул (offer_id):** {row['offer_id']}",
            f"- **Вендор:** {row['vendor']}",
            f"- **Категория:** {row['category_path'] or row['category']}",
            f"- **Тип лицензии:** {row['license_type'] or 'не указан'}",
            f"- **Срок:** {row['duration'] or 'не указан'}",
            f"- **Платформа:** {row['platform'] or 'не указана'}",
            f"- **Цена:** {price} {row['currency'] if price is not None else ''}".rstrip(),
            f"- **Наличие:** {'есть' if row['available'] else 'нет'}",
            f"- **Ссылка:** {row['url']}",
            f"- **Описание:** {_clean(row['description'])}",
            "",
        ])
    return "\n".join(lines)
