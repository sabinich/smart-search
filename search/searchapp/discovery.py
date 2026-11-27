"""Catalog discovery after an empty search, outside its relevance and attribution."""

from .normalize import interpret
from .offers import OFFER_COLUMNS, OFFER_FILTERS, category_scope, public_offer
from .search import search_parameters


_DEFAULT_CATEGORIES = (
    "Операционные системы", "Антивирусы для организаций",
    "Программное обеспечение для резервного копирования", "Ноутбуки",
    "Коммутаторы", "Мониторы", "ИБП (Источники бесперебойного питания)",
)
_RECENT_CLICKS = f"""
WITH clicks AS MATERIALIZED (
    SELECT event.offer_id,event.search_id
    FROM analytics_events event
    WHERE event.event_type='click' AND event.result_group='primary'
      AND event.received_at >= statement_timestamp() - interval '30 days'
    ORDER BY event.received_at DESC LIMIT 3000
), clicked AS (
    SELECT viewed.doc_key,count(DISTINCT event.search_id) AS traffic
    FROM clicks event JOIN catalog_offers viewed USING (offer_id)
    GROUP BY viewed.doc_key HAVING count(DISTINCT event.search_id) >= 3
    ORDER BY traffic DESC,viewed.doc_key LIMIT 36
)
SELECT slot.*
FROM clicked CROSS JOIN LATERAL (
    SELECT {OFFER_COLUMNS}
    FROM catalog_offers o JOIN catalog_categories c USING(category_id)
    WHERE o.doc_key=clicked.doc_key AND {OFFER_FILTERS}
    ORDER BY (o.price IS NULL),length(o.title),o.offer_id LIMIT 1
) slot ORDER BY clicked.traffic DESC,clicked.doc_key LIMIT 4
"""
_PICKS = f"""
WITH categories AS MATERIALIZED (
    SELECT category.category_id,coalesce(array_position(%(preferred_ids)s,category.category_id),
                                          20 + array_position(%(default_categories)s,category.name),999) AS preference
    FROM catalog_categories category
    WHERE ((%(category_scope)s::text[] IS NOT NULL AND category.category_id = ANY(%(category_scope)s))
       OR (%(category_scope)s::text[] IS NULL AND category.name = ANY(%(default_categories)s)))
      AND EXISTS (SELECT 1 FROM catalog_offers o WHERE o.category_id=category.category_id AND {OFFER_FILTERS})
    ORDER BY preference,category.category_id LIMIT 96
), candidates AS (
    SELECT categories.preference,slot.*
    FROM categories CROSS JOIN LATERAL (
        SELECT {OFFER_COLUMNS}, row_number() OVER (ORDER BY o.offer_id) AS category_position
        FROM catalog_offers o JOIN catalog_categories c USING(category_id)
        WHERE o.category_id=categories.category_id AND {OFFER_FILTERS}
        ORDER BY o.offer_id LIMIT 8
    ) slot
), distinct_picks AS (
    SELECT DISTINCT ON (doc_key) * FROM candidates
    ORDER BY doc_key,category_position,preference
)
SELECT * FROM distinct_picks ORDER BY category_position,preference,offer_id LIMIT 4
"""


def discovery_context(filters, recent_kind):
    return filters.get("kind") or recent_kind


def public_discovery(rows, context, kind):
    seen = set()
    items = []
    for row in rows:
        if row["doc_key"] in seen:
            continue
        seen.add(row["doc_key"])
        offer = public_offer(row)
        for private in ("traffic", "preference", "category_position"):
            offer.pop(private, None)
        items.append(offer)
    return {"kind": kind, "items": items, "context": context} if items else None


def _catalog_picks(conn, params, context, *, personalized=False):
    popular = conn.execute(_RECENT_CLICKS, params).fetchall()
    if len(popular) == 4:
        return public_discovery(popular, context, "personalized" if personalized else "popular")
    offers = conn.execute(_PICKS, params).fetchall()
    already_picked = {offer["doc_key"] for offer in popular}
    extra = [offer for offer in offers if offer["doc_key"] not in already_picked][:4 - len(popular)]
    kind = "personalized" if personalized else "catalog" if extra else "popular"
    return public_discovery([*popular, *extra], context, kind)


def discover(conn, filters, recent_kind, recent_categories=()):
    if filters.get("available") is False:
        return None
    context = discovery_context(filters, recent_kind)
    scope = {**filters, "available": True}
    if filters.get("kind"):
        scope["kind"] = filters["kind"]
    params = search_parameters(conn, interpret(""), scope)
    if params["category_scope"] == []:
        return None
    params["default_categories"] = list(_DEFAULT_CATEGORIES)
    params["preferred_ids"] = list(dict.fromkeys(recent_categories))
    if recent_categories:
        relevant = category_scope(conn, params["preferred_ids"])
        if params["category_scope"] is not None:
            allowed = set(params["category_scope"])
            relevant = [category for category in relevant if category in allowed]
        if relevant:
            picks = _catalog_picks(conn, {**params, "category_scope": relevant}, filters.get("kind"),
                                  personalized=True)
            if picks:
                return picks
    if context and not filters.get("kind"):
        picks = _catalog_picks(conn, {**params, "kind": context}, context, personalized=True)
        if picks:
            return picks
    return _catalog_picks(conn, params, filters.get("kind"))
