"""Catalog-backed analog candidates for exact hardware identities."""

import re

from psycopg.types.json import Jsonb

from .normalize import UNKNOWN, sku_key, text_key
from .offers import ELIGIBLE, OFFER_COLUMNS, public_offer


_HDD_LEAF = "78997"
_DISK_TITLE = r"^жесткий диск([[:space:]]|$)"
_OTHER_ROLE = r"\m(внешн[[:alpha:]]*|корпус|адаптер|переходник|кронштейн|креплен[[:alpha:]]*|корзин[[:alpha:]]*)\M"
_UNKNOWN_IDENTITY = frozenset(UNKNOWN | {"", "—", "n/a", "unknown", "none", "0"})
_MAX_RESULTS = 4
_MAX_CANDIDATES = 32

# Compare the drive's declared application, physical design and rated fields.
_FIXED_FIELDS = {"Тип": ["HDD"], "Интерфейс": ["SATA3"], "Форм-фактор": ["3.5in"]}
_NUMERIC_FIELDS = ("Ёмкость диска", "Кеш", "Скорость вращения")
_PURPOSES = {
    frozenset({"для пк"}),
    frozenset({"для nas"}),
    frozenset({"для систем видеонаблюдения"}),
    frozenset({"для сервера"}),
    frozenset({"для сервера", "для цод"}),
}
_POSITIVE_INTEGER = re.compile(r"[1-9][0-9]{0,5}")

_ROLE = """
    {alias}.kind = 'hardware' AND {alias}.category_id = %(analog_category)s
    AND {alias}.title_norm ~ %(analog_title)s AND {alias}.title_norm !~ %(analog_other_role)s
    AND coalesce({alias}.attributes -> 'Warning', '[]'::jsonb) = '[]'::jsonb
"""

_SAME_SIGNATURE = """
    {alias}.attributes @> %(analog_signature)s::jsonb
    AND NOT EXISTS (
        SELECT 1 FROM jsonb_each(%(analog_signature)s::jsonb) AS field(key, expected)
        WHERE (field.expected @> ({alias}.attributes -> field.key)) IS NOT TRUE
    )
"""

_ANCHOR = f"""
SELECT o.doc_key, o.offer_id, o.title_norm, o.url, o.vendor, o.vendor_code_norm,
       o.currency, o.attributes
FROM catalog_offers AS o
JOIN catalog_categories AS c USING (category_id)
WHERE o.offer_id = %(analog_source)s AND o.vendor_code_norm = %(analog_code)s
    AND replace(lower(btrim(o.vendor)), 'ё', 'е') = %(analog_vendor)s
    AND {_ROLE.format(alias="o")}
    AND replace(lower(c.name), 'ё', 'е') = 'жесткие диски'
    AND NOT EXISTS (SELECT 1 FROM catalog_categories AS child WHERE child.parent_id = c.category_id)
"""

_CANDIDATES = f"""
WITH source AS ({_ANCHOR}), confirmed_source AS (
    SELECT 1 FROM source
    WHERE source.doc_key = %(analog_source_doc)s AND source.title_norm = %(analog_source_title)s
        AND source.url = %(analog_source_url)s AND source.currency = %(analog_currency)s
        AND {_SAME_SIGNATURE.format(alias="source")}
        AND NOT EXISTS (
            SELECT 1 FROM catalog_offers AS sibling
            WHERE NOT %(analog_by_offer_id)s AND sibling.vendor_code_norm = %(analog_code)s
                AND sibling.offer_id <> %(analog_source)s
                AND (
                    replace(lower(btrim(sibling.vendor)), 'ё', 'е') = %(analog_vendor)s
                    AND {_ROLE.format(alias="sibling")}
                    AND {_SAME_SIGNATURE.format(alias="sibling")}
                ) IS NOT TRUE
        )
), models AS (
    SELECT DISTINCT ON (lower(btrim(o.vendor)), o.vendor_code_norm) {OFFER_COLUMNS}
    FROM catalog_offers AS o
    JOIN catalog_categories AS c USING (category_id)
    CROSS JOIN confirmed_source
    WHERE {_ROLE.format(alias="o")}
        AND o.available IS TRUE AND o.price > 0
        AND o.offer_id <> %(analog_source)s AND o.doc_key <> %(analog_source_doc)s
        AND o.title_norm <> %(analog_source_title)s AND o.url <> %(analog_source_url)s
        AND o.vendor_code_norm <> %(analog_code)s
        AND o.vendor_code_norm <> ALL(%(analog_unknown)s::text[])
        AND lower(btrim(o.vendor)) <> ALL(%(analog_unknown)s::text[])
        AND {_SAME_SIGNATURE.format(alias="o")}
        AND {ELIGIBLE}
    ORDER BY lower(btrim(o.vendor)), o.vendor_code_norm,
             (o.currency = %(analog_currency)s) DESC, o.currency, o.price, o.offer_id
)
SELECT * FROM models
ORDER BY (currency = %(analog_currency)s) DESC, currency, price, offer_id
LIMIT %(analog_cap)s
"""

_REASON = ("По данным каталога совпадают назначение, форм-фактор, интерфейс, ёмкость, "
           "частота вращения и объём кеша жесткого диска.")


def _hdd_signature(attributes):
    if not isinstance(attributes, dict) or any(attributes.get(key) != value for key, value in _FIXED_FIELDS.items()):
        return None

    purposes = attributes.get("Назначение")
    if not isinstance(purposes, list) or not all(isinstance(value, str) for value in purposes):
        return None
    purpose_keys = frozenset(map(text_key, purposes))
    if len(purposes) != len(purpose_keys) or purpose_keys not in _PURPOSES:
        return None

    signature = {**_FIXED_FIELDS, "Назначение": purposes}
    for key in _NUMERIC_FIELDS:
        values = attributes.get(key)
        if (not isinstance(values, list) or len(values) != 1 or not isinstance(values[0], str)
                or not _POSITIVE_INTEGER.fullmatch(values[0])):
            return None
        signature[key] = values
    return signature


def analogous_offers(conn, anchor, params, limit=4):
    """Return priced, available candidates for a caller-confirmed exact catalog offer.

    The caller decides whether direct priced results are absent. Supply the
    anchor offer ID, vendor and either vendor_code_norm, model_identity or
    vendor_code. This reader reapplies the caller's full offer eligibility scope.
    """
    if limit <= 0 or not anchor:
        return []

    source_id = anchor.get("offer_id")
    vendor = text_key(anchor.get("vendor"))
    code = sku_key(anchor.get("vendor_code_norm") or anchor.get("model_identity") or anchor.get("vendor_code"))
    if not source_id or vendor in _UNKNOWN_IDENTITY or code in _UNKNOWN_IDENTITY:
        return []
    exact = params.get("code")
    by_offer_id = bool(params.get("numeric_code") and exact == source_id)
    if exact and sku_key(exact) != code and not by_offer_id:
        return []

    lookup = {
        "analog_source": source_id, "analog_vendor": vendor, "analog_code": code,
        "analog_category": _HDD_LEAF, "analog_title": _DISK_TITLE, "analog_other_role": _OTHER_ROLE,
    }
    source = conn.execute(_ANCHOR, lookup).fetchone()
    if not source or not (signature := _hdd_signature(source["attributes"])):
        return []

    candidates = conn.execute(_CANDIDATES, {
        **params, **lookup,
        "analog_source_doc": source["doc_key"], "analog_source_title": source["title_norm"],
        "analog_source_url": source["url"], "analog_currency": source["currency"],
        "analog_signature": Jsonb(signature), "analog_unknown": sorted(_UNKNOWN_IDENTITY),
        "analog_cap": _MAX_CANDIDATES, "analog_by_offer_id": by_offer_id,
    }).fetchall()
    seen = set()
    results = []
    for candidate in candidates:
        keys = {("doc", candidate["doc_key"]), ("title", candidate["title_norm"]),
                ("url", candidate["url"])}
        if seen.intersection(keys):
            continue
        seen.update(keys)
        results.append({**public_offer(candidate), "relation": "analog", "reason": _REASON,
                        "evidence_kind": "catalog_signature_match", "source_offer_id": source["offer_id"],
                        "source_doc_key": source["doc_key"]})
        if len(results) == min(limit, _MAX_RESULTS):
            break
    return results
