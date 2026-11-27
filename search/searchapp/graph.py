"""Evidence-backed catalog recommendations and optional manual review candidates."""

from collections.abc import Iterable, Mapping

from .offers import ELIGIBLE


_ANCHORS = """
WITH input_hits AS (
    SELECT hit.doc_key, hit.offer_id, hit.hit_order, offer.doc_key AS offer_doc_key,
           offer.available AS offer_available
    FROM unnest(%(doc_keys)s::text[], %(offer_ids)s::text[]) WITH ORDINALITY AS hit(doc_key, offer_id, hit_order)
    LEFT JOIN catalog_offers AS offer ON offer.offer_id = hit.offer_id
), primary_docs AS (
    SELECT doc_key FROM input_hits WHERE doc_key IS NOT NULL
    UNION
    SELECT offer_doc_key FROM input_hits WHERE offer_doc_key IS NOT NULL
), anchors AS (
    SELECT hit.hit_order, doc.doc_key, anchor.kind, anchor.id
    FROM input_hits AS hit
    JOIN search_documents AS doc ON doc.doc_key = COALESCE(hit.doc_key, hit.offer_doc_key)
        AND doc.has_available IS TRUE
    CROSS JOIN LATERAL (
        SELECT 'offer', hit.offer_id WHERE hit.offer_id IS NOT NULL

        UNION ALL

        SELECT 'offer', o.offer_id
        FROM catalog_offers AS o
        WHERE hit.offer_id IS NULL AND doc.kind = 'hardware'
            AND o.doc_key = doc.doc_key AND o.kind = 'hardware' AND o.available IS TRUE

        UNION ALL

        SELECT 'family', substring(doc.doc_key FROM 8)
        WHERE starts_with(doc.doc_key, 'family:') AND EXISTS (
            SELECT 1 FROM catalog_offers AS o
            WHERE o.doc_key = doc.doc_key AND 'family:' || o.family_id = doc.doc_key
                AND o.available IS TRUE AND (hit.offer_id IS NULL OR o.offer_id = hit.offer_id)
        )
    ) AS anchor(kind, id)
    WHERE hit.offer_id IS NULL OR (hit.offer_available IS TRUE AND hit.offer_doc_key = doc.doc_key)
)
"""


_HAS_OUTGOING_EDGES = _ANCHORS + """
SELECT EXISTS (
    SELECT 1
    FROM anchors AS anchor
    JOIN recommendation_published_edges AS edge
        ON (edge.source_kind, edge.source_id) = (anchor.kind, anchor.id)
) AS has_edges
"""


_RECOMMEND_QUERY = _ANCHORS + """
, eligible_targets AS NOT MATERIALIZED (
    SELECT o.* FROM catalog_offers AS o WHERE o.available IS TRUE AND o.price > 0 {eligibility}
), published_edges AS (
    SELECT edge.*,
           coalesce(edge.source_vendor, seed.vendor) AS pinned_source_vendor,
           coalesce(edge.target_vendor, seed.vendor) AS pinned_target_vendor
    FROM recommendation_published_edges AS edge
    -- Migration 013 pins vendor codes for this seed. Those codes are vendor-scoped.
    LEFT JOIN (VALUES ('233412', '233405', 'MikroTik')) AS seed(source_id, target_id, vendor)
        ON (edge.source_id, edge.target_id) = (seed.source_id, seed.target_id)
        AND edge.source_kind = 'offer' AND edge.target_kind = 'offer' AND edge.relation = 'compatible_with'
), matches AS (
    SELECT doc.doc_key, offer.offer_id, offer.title, offer.vendor, offer.category_id,
           category.name AS category, category.root_id AS category_root_id,
           offer.kind, offer.family_id, offer.available AS availability,
           offer.price, offer.currency, offer.url,
           edge.target_kind, edge.relation,
           CASE WHEN edge.relation = 'topical' THEN 'Тематическая связь. ' || edge.reason
                ELSE edge.reason END AS reason,
           edge.source_url, edge.version, edge.verified_on,
           proof.checked AS programmatically_verified,
           anchor.doc_key AS source_doc_key,
           CASE WHEN anchor.kind = 'offer' THEN anchor.id END AS source_offer_id,
           anchor.hit_order,
           CASE edge.relation WHEN 'compatible_with' THEN 0 WHEN 'complements' THEN 1 ELSE 2 END AS priority
    FROM anchors AS anchor
    JOIN published_edges AS edge ON (edge.source_kind, edge.source_id) = (anchor.kind, anchor.id)
    CROSS JOIN LATERAL (SELECT edge.source_kind = 'offer' AND edge.target_kind = 'offer'
        AND edge.relation IN ('compatible_with', 'complements')
        AND edge.pinned_source_vendor IS NOT NULL AND edge.source_vendor_code IS NOT NULL
        AND edge.pinned_target_vendor IS NOT NULL AND edge.target_vendor_code IS NOT NULL AS checked) AS proof
    JOIN LATERAL (
        SELECT candidate.* FROM eligible_targets AS candidate
        WHERE edge.target_kind = 'offer' AND candidate.offer_id = edge.target_id
            AND (edge.pinned_target_vendor IS NULL OR candidate.vendor = edge.pinned_target_vendor)
            AND (edge.target_vendor_code IS NULL OR candidate.vendor_code = edge.target_vendor_code)

        UNION ALL

        (SELECT candidate.* FROM eligible_targets AS candidate
         WHERE edge.target_kind = 'family' AND candidate.doc_key = 'family:' || edge.target_id
             AND candidate.family_id = edge.target_id
         ORDER BY (lower(candidate.title) ~ 'почтов[[:alpha:]]* ящик|набор обучени|учебн[[:alpha:]]* курс') ASC,
                  (lower(btrim(candidate.license_type)) IN ('full', 'полная версия')) DESC NULLS LAST,
                  char_length(candidate.title), candidate.offer_id
         LIMIT 1)
    ) AS offer ON TRUE
    JOIN search_documents AS doc ON doc.doc_key = offer.doc_key AND doc.has_available IS TRUE
    JOIN catalog_categories AS category ON category.category_id = offer.category_id
    WHERE edge.relation IN ('compatible_with', 'complements', 'topical')
        AND (NOT %(require_verified)s OR proof.checked)
        AND ((edge.pinned_source_vendor IS NULL AND edge.source_vendor_code IS NULL) OR EXISTS (
            SELECT 1 FROM catalog_offers AS source
            WHERE source.offer_id = anchor.id
                AND (edge.pinned_source_vendor IS NULL OR source.vendor = edge.pinned_source_vendor)
                AND (edge.source_vendor_code IS NULL OR source.vendor_code = edge.source_vendor_code)
        ))
        AND NOT EXISTS (SELECT 1 FROM primary_docs WHERE primary_docs.doc_key = doc.doc_key)
), unique_cards AS (
    SELECT DISTINCT ON (doc_key) * FROM matches
    ORDER BY doc_key, priority, hit_order, offer_id NULLS LAST, source_offer_id NULLS LAST, target_kind, source_url
)
SELECT doc_key, offer_id, title, vendor, category, category_id, category_root_id, kind, family_id,
       availability, price, currency, url, target_kind, relation, reason, source_url, source_url AS evidence_url,
       version, verified_on, source_doc_key, source_offer_id, programmatically_verified,
       'reviewed_catalog_edge' AS evidence_kind
FROM unique_cards
ORDER BY priority, hit_order, doc_key
LIMIT %(limit)s
"""
_RECOMMEND = _RECOMMEND_QUERY.format(eligibility="")
_RECOMMEND_SCOPED = _RECOMMEND_QUERY.format(eligibility=f"AND {ELIGIBLE}")


_BOUGHT_TOGETHER = _ANCHORS + """
, matches AS (
    SELECT doc.doc_key, offer.offer_id, offer.title, offer.vendor, offer.category_id,
           category.name AS category, category.root_id AS category_root_id,
           offer.kind, offer.family_id, offer.available AS availability, offer.price, offer.currency, offer.url,
           anchor.doc_key AS source_doc_key, anchor.id AS source_offer_id, anchor.hit_order,
           pair.support_count, pair.lift, snapshot.basket_count,
           pair.support_count::double precision / snapshot.basket_count AS support_fraction,
           pair.support_count::double precision / pair.anchor_count AS confidence,
           snapshot.published_at AS evidence_published_at
    FROM recommendation_basket_snapshot AS snapshot
    CROSS JOIN anchors AS anchor
    JOIN LATERAL (
        SELECT offer_b AS target_id, support_count, lift, count_a AS anchor_count
        FROM recommendation_basket_pairs WHERE offer_a = anchor.id

        UNION ALL

        SELECT offer_a, support_count, lift, count_b
        FROM recommendation_basket_pairs WHERE offer_b = anchor.id
    ) AS pair ON TRUE
    JOIN catalog_offers AS offer ON offer.offer_id = pair.target_id AND offer.available IS TRUE AND offer.price > 0
    JOIN search_documents AS doc ON doc.doc_key = offer.doc_key AND doc.has_available IS TRUE
    JOIN catalog_categories AS category ON category.category_id = offer.category_id
    WHERE anchor.kind = 'offer' AND snapshot.basket_count > 0
        AND pair.support_count BETWEEN snapshot.min_support AND snapshot.basket_count
        AND pair.lift >= snapshot.min_lift
        AND (%(verified_sources)s::text[] IS NULL OR EXISTS (
            SELECT 1 FROM unnest(%(verified_sources)s::text[], %(verified_targets)s::text[]) AS verified(source_id, target_id)
            WHERE verified.source_id=anchor.id AND verified.target_id=offer.offer_id
        ))
        AND NOT EXISTS (SELECT 1 FROM primary_docs WHERE primary_docs.doc_key = doc.doc_key)
), unique_cards AS (
    SELECT DISTINCT ON (doc_key) * FROM matches
    ORDER BY doc_key, support_count DESC, lift DESC, hit_order, offer_id, source_offer_id
)
SELECT doc_key, offer_id, title, vendor, category, category_id, category_root_id, kind, family_id,
       availability, price, currency, url, source_doc_key, source_offer_id, support_count,
       basket_count, lift, support_fraction, confidence, evidence_published_at,
       'offer' AS target_kind, 'bought_together' AS relation, 'paid_order_cooccurrence' AS evidence_kind,
       format('Вместе в %%s оплаченных заказах.', support_count) AS reason,
       NULL::text AS source_url, NULL::text AS evidence_url
FROM unique_cards
ORDER BY support_count DESC, lift DESC, hit_order, offer_id, source_offer_id
LIMIT %(limit)s
"""


_REVIEW = """
SELECT other.offer_id, other.doc_key, COUNT(*) AS shared_count, 'needs_review' AS status,
       jsonb_agg(jsonb_build_object('relation', feature.relation, 'target_kind', feature.target_kind,
                 'target_id', feature.target_id, 'attribute_name', feature.attribute_name)
                 ORDER BY feature.relation, feature.attribute_name, feature.target_id) AS shared_features
FROM catalog_offers AS anchor
JOIN catalog_offers AS other ON other.offer_id = ANY(%s::text[]) AND other.available IS TRUE
    AND other.doc_key <> anchor.doc_key
JOIN recommendation_structural_edges AS seed ON seed.source_id = anchor.offer_id
    AND seed.source_kind = 'offer' AND seed.relation IN ('of_vendor', 'in_category', 'has_attribute')
JOIN recommendation_structural_edges AS feature ON feature.source_id = other.offer_id
    AND feature.source_kind = 'offer' AND feature.relation = seed.relation
    AND feature.target_kind = seed.target_kind AND feature.target_id = seed.target_id
    AND feature.attribute_name IS NOT DISTINCT FROM seed.attribute_name
WHERE anchor.offer_id = %s
GROUP BY other.offer_id, other.doc_key
ORDER BY shared_count DESC, other.offer_id
LIMIT %s
"""


def _key(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _recommend(conn, query: str, primary: list[dict], limit: int,
               scope: Mapping[str, object] | None = None, *, require_verified=False) -> list[dict]:
    if limit <= 0:
        return []

    doc_keys = []
    offer_ids = []
    for hit in primary:
        doc_key = _key(hit.get("doc_key"))
        offer_id = _key(hit.get("offer_id"))
        if doc_key is not None or offer_id is not None:
            doc_keys.append(doc_key)
            offer_ids.append(offer_id)
    if not doc_keys:
        return []

    anchor_params = {"doc_keys": doc_keys, "offer_ids": offer_ids}
    # Avoid planning relationship targets when none of the selected offers have outgoing evidence.
    if (query in (_RECOMMEND, _RECOMMEND_SCOPED)
            and not conn.execute(_HAS_OUTGOING_EDGES, anchor_params).fetchone()["has_edges"]):
        return []

    params = {"offer_family": None, "license_counts": [], **(scope or {}), **anchor_params,
              "limit": limit, "require_verified": require_verified}
    return conn.execute(query, params).fetchall()


def recommend(conn, primary: list[dict], *, limit: int = 4,
              scope: Mapping[str, object] | None = None, require_verified=False) -> list[dict]:
    """Return available, directly reviewed recommendations on a psycopg dict-row connection.

    Each primary hit supplies a doc_key, an offer_id, or both. A software family
    hit supplies exact-offer evidence only when it includes its selected offer_id.
    Scope supplies the parameters for offers.ELIGIBLE and filters targets before ranking.
    """
    query = _RECOMMEND if scope is None else _RECOMMEND_SCOPED
    return _recommend(conn, query, primary, limit, scope, require_verified=require_verified)


def recommend_bought_together(conn, primary: list[dict], *, limit: int = 4,
                              verified_pairs: Iterable[tuple[str, str]] | None = None) -> list[dict]:
    """Filter to proven source/target pairs before applying the recommendations limit."""
    pairs = None if verified_pairs is None else list(verified_pairs)
    if pairs == []:
        return []
    scope = {"verified_sources": [source for source, _ in pairs] if pairs else None,
             "verified_targets": [target for _, target in pairs] if pairs else None}
    return _recommend(conn, _BOUGHT_TOGETHER, primary, limit, scope)


def review_candidates(
    conn, source_offer_id: str, candidate_offer_ids: Iterable[str], *, limit: int = 20
) -> list[dict]:
    """Rank a caller-supplied shortlist by shared catalog features for manual review."""
    if limit <= 0 or _key(source_offer_id) is None:
        return []
    candidate_ids = list(dict.fromkeys(
        offer_id for offer_id in candidate_offer_ids if _key(offer_id) is not None
    ))
    if not candidate_ids:
        return []

    return conn.execute(_REVIEW, (candidate_ids, source_offer_id, limit)).fetchall()
