"""Narrow software bundles checked against licensed catalog offers and a vendor matrix."""

import re

from .normalize import text_key
from .offers import OFFER_COLUMNS, public_offer


_ASTRA = re.compile(r"\b(?:astra linux special edition|alse)\s+(?P<version>1\.[678])"
                    r"(?:\.\d+)?(?![\d.])")
_X86_64 = re.compile(r"\b(?:[xх]86[-_]64|amd64)\b")
_PLATFORM_FIELD = re.compile(r"(?:^|•)\s*платформа\s*:\s*([^•]+)", re.I)
_ASTRA_PLATFORMS = re.compile(r"\bastra linux special edition\s*(?P<versions>(?:1\.\d+|\d)"
                              r"(?:\s*/\s*1\.\d+)*)")
_SCANNER_SOURCE = "https://npo-echelon.ru/scaner_vs/"
_SCANNER_VARIANTS = f"""
SELECT {OFFER_COLUMNS}, o.attributes->'Платформа' AS declared_platforms, o.description
FROM catalog_offers o JOIN catalog_categories c USING(category_id)
WHERE o.family_id='46421' AND o.kind='software' AND o.available AND o.price>0
  AND o.license_type='полная версия'
  AND o.vendor_code_norm ~ '^scaner-vs-7-[0-9]+-b-f(-el)?$'
ORDER BY o.price,o.offer_id
"""


def astra_base_version(offer):
    if (offer.get("family_id") != "121231" or offer.get("availability") is not True
            or offer.get("license_type") != "полная версия"):
        return None
    title = text_key(offer["title"])
    version = _ASTRA.search(title) if _X86_64.search(title) else None
    return version["version"] if version else None


def scanner_platform_declared(offer, version):
    values = offer.get("declared_platforms") or []
    declared = [*values, *_PLATFORM_FIELD.findall(offer.get("description") or "")]
    for value in declared:
        if isinstance(value, str) and (match := _ASTRA_PLATFORMS.search(text_key(value))):
            if version in (part.strip() for part in match["versions"].split("/")):
                return True
    return False


def software_addons(conn, primary):
    anchors = [(offer, version) for offer in primary if (version := astra_base_version(offer))]
    if not anchors or any(offer.get("family_id") == "46421" for offer in primary):
        return []
    for candidate in conn.execute(_SCANNER_VARIANTS):
        for source, version in anchors:
            organization = {text_key(value) for value in source.get("organization_type") or []}
            applicable = {text_key(value) for value in candidate.get("organization_type") or []}
            if organization and not organization.intersection(applicable):
                continue
            if not scanner_platform_declared(candidate, version):
                continue
            offer = public_offer({key: value for key, value in candidate.items()
                                  if key not in {"declared_platforms", "description"}})
            return [{**offer, "relation": "compatible_with", "programmatically_verified": True,
                     "source_doc_key": source["doc_key"], "source_offer_id": source["offer_id"],
                     "evidence_kind": "catalog_and_vendor_platform", "source_url": _SCANNER_SOURCE,
                     "evidence_url": _SCANNER_SOURCE,
                     "reason": (f"Базовая лицензия «Сканер-ВС 7» для аудита инфраструктуры. "
                                f"Оффер и производитель указывают поддержку Astra Linux SE {version}.")}]
    return []
