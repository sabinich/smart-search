from .hardware_specs import SPEC_ELIGIBILITY
from .normalize import text_key


OFFER_COLUMNS = """
    o.doc_key,o.offer_id,o.family_id,o.title,o.title_norm,o.vendor,o.category_id,o.kind,
    o.vendor_code_norm AS model_identity,
    o.available AS availability,o.price,o.currency,o.url,o.image_url,
    c.name AS category,c.root_id AS category_root_id,
    o.license_type,o.platform,o.duration,
    o.attributes->'Версия' AS edition,o.attributes->'Тип организации' AS organization_type
"""
OFFER_FILTERS = f"""
    (o.available = %(available)s::boolean OR %(available)s::boolean IS NULL)
    AND (%(inventory)s::text <> 'priced' OR o.price > 0)
    AND (%(inventory)s::text <> 'quote' OR o.price IS NULL OR o.price <= 0)
    AND (%(kind)s::text IS NULL OR o.kind = %(kind)s)
    AND (%(offer_family)s::text IS NULL OR o.family_id = %(offer_family)s)
    AND (%(vendor)s::text[] IS NULL OR lower(o.vendor) = ANY(%(vendor)s))
    AND (%(license_type)s::text[] IS NULL OR string_to_array(o.license_type,'|') && %(license_type)s
         OR (o.kind='software' AND o.license_type IS NULL AND 'подписка' = ANY(%(license_type)s)
             AND o.title_norm ~ '(?:[(,;] *подписка\\M|^подписка\\M)'
             AND o.title_norm !~ '\\m(?:продлен[[:alpha:]]*|обновлен[[:alpha:]]*|переход[[:alpha:]]*)\\M'))
    AND (%(duration)s::text[] IS NULL OR string_to_array(o.duration,'|') && %(duration)s
         OR (o.kind='software' AND o.duration IS NULL AND 'бессрочная' = ANY(%(duration)s)
             AND o.title_norm ~ '(?:^бессрочная лицензия\\M|[,;] *бессрочн(?:ая|о)[ .]*$)'
             AND o.title_norm !~ '\\m(?:подписк[[:alpha:]]*|переход[[:alpha:]]*)\\M'))
    AND (%(platform)s::text[] IS NULL OR string_to_array(o.platform,'|') && %(platform)s)
    AND (%(edition)s::text[] IS NULL OR EXISTS (SELECT 1 FROM jsonb_array_elements_text(o.attributes->'Версия') e(value)
        WHERE replace(lower(e.value),'ё','е') = ANY(%(edition)s)))
    AND (%(organization_type)s::text[] IS NULL OR EXISTS (
        SELECT 1 FROM jsonb_array_elements_text(o.attributes->'Тип организации') org(value)
        WHERE replace(lower(org.value),'ё','е') = ANY(%(organization_type)s)))
    AND (%(category_scope)s::text[] IS NULL OR o.category_id = ANY(%(category_scope)s))
    AND (%(topic_title)s = '' OR o.title_norm ~* %(topic_title)s)
    AND (%(min_price)s::numeric IS NULL OR (o.currency = 'RUB' AND o.price >= %(min_price)s))
    AND (%(max_price)s::numeric IS NULL OR (o.currency = 'RUB' AND o.price <= %(max_price)s))
    AND (%(min_seats)s::int IS NULL OR coalesce(
         (SELECT max(CASE WHEN capacity.value ~ '^[0-9]{{1,6}}$' THEN capacity.value::int END)
          FROM jsonb_array_elements_text(o.attributes->'К-во пользователей до') capacity(value)),
         substring(o.title_norm FROM '\\m([1-9][0-9]{{0,5}})[- ]+(?:пользовател|рабоч[[:alpha:]]+ (?:мест|станци)|'
                   'учетн[[:alpha:]]+ запис|сотрудник|разработчик|монтажер|человек|users?\\M|'
                   '(?:одновременных[ -]+)?(?:онлайн[ -]+)?(?:участник|зрител))')::int
    ) >= %(min_seats)s)
    AND NOT EXISTS (SELECT 1 FROM unnest(%(releases)s::text[]) AS release(version)
        WHERE o.title_norm !~ ('(^|[^[:alnum:].])' || replace(release.version,'.','[.]') || '([^[:alnum:].]|$)'))
    AND NOT EXISTS (SELECT 1 FROM unnest(%(license_counts)s::text[]) AS required(pattern)
        WHERE o.title_norm !~ required.pattern)
    AND NOT EXISTS (
       SELECT 1 FROM unnest(%(title_anchors)s::text[]) AS anchor(word)
       WHERE NOT ((anchor.word = 'macos' AND
                    (coalesce(o.platform, '') ~* 'mac|os x' OR o.title_norm ~ '\\m(?:mac|macos|мас|мак|os x)\\M'))
               OR anchor.word = ANY(regexp_split_to_array(o.title_norm,'[^[:alnum:]]+'))
               OR to_tsvector('pg_catalog.russian',o.title) @@ plainto_tsquery('pg_catalog.russian',anchor.word)
               OR to_tsvector('pg_catalog.simple',o.title) @@ plainto_tsquery('pg_catalog.simple',anchor.word))
    )
    AND (%(equipment)s::text[] IS NULL OR (o.category_id = ANY(%(equipment)s) AND o.title_norm NOT LIKE 'рабочая станция%%'))
"""
ELIGIBLE = OFFER_FILTERS + f" AND {SPEC_ELIGIBILITY}"

CATALOG_FAMILY_TITLES = {"121231": "Astra Linux Special Edition"}
OFFER_OPTIONS = ("edition", "duration", "license_type", "platform", "organization_type")


def list_values(value):
    if isinstance(value, list):
        return value
    return None if value is None else [value]


def category_scope(conn, category):
    if category is None:
        return None
    rows = conn.execute("""
        WITH RECURSIVE selected(category_id) AS (
            SELECT category_id FROM catalog_categories WHERE category_id = ANY(%s)
            UNION
            SELECT c.category_id FROM catalog_categories c JOIN selected s ON s.category_id=c.parent_id
        ) SELECT category_id FROM selected
    """, (list_values(category),))
    return [row["category_id"] for row in rows]


def public_offer(row):
    return {name: value for name, value in row.items()
            if name not in {"title_norm", "score", "class_name", "model_identity"}}


def _family_title(row):
    if title := CATALOG_FAMILY_TITLES.get(row["family_id"]):
        return title
    return row["title"].split(",", 1)[0].split(" (", 1)[0].strip() or row["title"]


def family_counts(conn, cards, params):
    family_cards = {row["doc_key"]: row for row in cards if row.get("family_id")}
    if not family_cards:
        return
    rows = conn.execute(f"""
        SELECT o.doc_key, count(*) AS total FROM catalog_offers o
        WHERE o.doc_key = ANY(%(docs)s) AND {ELIGIBLE}
        GROUP BY o.doc_key
    """, {**params, "docs": list(family_cards)})
    for match in rows:
        row = family_cards[match["doc_key"]]
        row["family"] = {"title": _family_title(row), "offer_count": match["total"]}


def family_alternatives(conn, cards, params, *, limit):
    """Return distinct configurations of the already matched products."""
    seeds = [card for card in cards if card.get("family", {}).get("offer_count", 0) > 1]
    if not seeds or limit < 1:
        return []
    rows = conn.execute(f"""
        WITH seed AS (
            SELECT * FROM unnest(%(families)s::text[], %(license_types)s::text[])
                 WITH ORDINALITY AS wanted(doc_key, seed_license, family_order)
        ), eligible AS (
            SELECT DISTINCT ON (o.doc_key, o.title_norm)
                {OFFER_COLUMNS}, seed.family_order,
                coalesce(o.attributes->'Версия','[]'::jsonb) AS edition_key,
                coalesce(o.attributes->'Тип организации','[]'::jsonb) AS organization_key
            FROM seed JOIN catalog_offers o USING (doc_key)
            JOIN catalog_categories c USING (category_id)
            WHERE {ELIGIBLE}
                AND o.offer_id <> ALL(%(already_shown)s)
                AND (seed.seed_license IS NOT DISTINCT FROM o.license_type OR
                     string_to_array(seed.seed_license,'|') && string_to_array(o.license_type,'|'))
            ORDER BY o.doc_key, o.title_norm, o.price ASC NULLS LAST, o.offer_id
        ), ordered AS (
            SELECT *, row_number() OVER (
                PARTITION BY doc_key, license_type, duration, platform, edition_key, organization_key
                ORDER BY price ASC NULLS LAST, length(title), offer_id
            ) AS option_order FROM eligible
        )
        SELECT * FROM ordered
        ORDER BY option_order, family_order, price ASC NULLS LAST, length(title), offer_id
        LIMIT %(fill_count)s
    """, {**params, "families": [row["doc_key"] for row in seeds],
          "license_types": [row["license_type"] for row in seeds],
          "already_shown": [row["offer_id"] for row in cards], "fill_count": limit}).fetchall()
    internal = {"family_order", "edition_key", "organization_key", "option_order"}
    return [{**{key: value for key, value in public_offer(row).items() if key not in internal},
             "reason": "Другой вариант найденного товара", "relation": "same_family"} for row in rows]


def _options(rows):
    options = {}
    for key in OFFER_OPTIONS:
        values = {value for row in rows for value in ((row[key] or "").split("|")
                  if not isinstance(row[key], list) else row[key]) if text_key(value) not in {"", "другое"}}
        if key == "duration":
            options[key] = sorted(values, key=lambda value: (not value.split()[0].isdigit(),
                                  int(value.split()[0]) if value.split()[0].isdigit() else value))
        else:
            options[key] = sorted(values, key=text_key)
    return options


def family_offers(conn, family_id, params, *, offset, limit):
    scoped = {**params, "doc_key": f"family:{family_id}", "offset": offset, "limit": limit}
    if params["category_scope"] == []:
        return {"offers": [], "total": 0, "next_offset": None, "options": {}}
    summary = conn.execute(f"""
        SELECT o.license_type,o.duration,o.platform,o.attributes->'Версия' AS edition,
               o.attributes->'Тип организации' AS organization_type,count(*) AS total
        FROM catalog_offers o WHERE o.doc_key = %(doc_key)s AND {ELIGIBLE}
        GROUP BY o.license_type,o.duration,o.platform,edition,organization_type
    """, scoped).fetchall()
    total = sum(row["total"] for row in summary)
    if offset >= total:
        return {"offers": [], "total": total, "next_offset": None, "options": _options(summary)}
    rows = conn.execute(f"""
        WITH ranked AS (
            SELECT {OFFER_COLUMNS},row_number() OVER (PARTITION BY o.license_type,o.duration,o.platform,o.attributes->'Версия'
                ORDER BY o.price ASC NULLS LAST,length(o.title),o.offer_id) AS option_rank
            FROM catalog_offers o JOIN catalog_categories c USING (category_id)
            WHERE o.doc_key = %(doc_key)s AND {ELIGIBLE}
        ) SELECT * FROM ranked
        ORDER BY option_rank, availability DESC, (license_type = 'полная версия') DESC NULLS LAST,
                 (platform IS NOT NULL) DESC,
                 price ASC NULLS LAST, title,offer_id
        LIMIT %(limit)s OFFSET %(offset)s
    """, scoped).fetchall()
    offers = [public_offer(row) for row in rows]
    for offer in offers:
        offer.pop("option_rank")
    next_offset = offset + len(offers)
    return {"offers": offers, "total": total, "next_offset": next_offset if next_offset < total else None,
            "options": _options(summary)}
