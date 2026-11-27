"""A catalog selection with current stock and prices for the storefront home."""

from .offers import OFFER_COLUMNS, public_offer
from .promotions import mark_promotion


_SECTIONS = (
    ("70824", "495888"),  # Notebooks
    ("445047", "380385"),  # Windows 11
    ("85741", "100938"),  # Switches
    ("650", "248970"),  # Business security
    ("1145", "473582"),  # Office
    ("86348", "119255"),  # Access points
    ("137938", "483311"),  # Video recorders
    ("1033", "527420"),  # Backup for workstations
)

_SHOWCASE = f"""
SELECT item.*
FROM unnest(%s::text[], %s::text[]) WITH ORDINALITY AS section(category_id, preferred, position)
CROSS JOIN LATERAL (
    SELECT {OFFER_COLUMNS}
    FROM catalog_offers o JOIN catalog_categories c USING (category_id)
    WHERE o.category_id = section.category_id AND o.available AND o.price > 0 AND o.currency = 'RUB'
      AND o.url IS NOT NULL
      AND (section.category_id <> '1033' OR o.title_norm ~ 'backup|б[эе]кап|резервн[[:alpha:]]+ копир')
      AND NOT (coalesce(o.quality_details->'warnings','[]'::jsonb) @> '[{{"code":"accessory_or_kit"}}]'::jsonb)
      AND (o.kind='hardware' OR (coalesce(o.license_type,'') !~ 'обновлен|продлен|поддерж'
           AND o.title_norm !~ '\\m(upgrade|renewal|продлен[[:alpha:]]*|обновлен[[:alpha:]]*|техподдержка)\\M'))
    ORDER BY (o.offer_id = section.preferred) DESC NULLS LAST,
             (o.image_url IS NOT NULL) DESC, o.price, o.offer_id
    LIMIT 1
) item ORDER BY section.position
"""


def catalog_showcase(conn):
    categories, suggestions = zip(*_SECTIONS)
    rows = conn.execute(_SHOWCASE, (list(categories), list(suggestions))).fetchall()
    unique = {row["doc_key"]: mark_promotion(public_offer(row)) for row in rows}
    return {"kind": "catalog", "items": list(unique.values())}
