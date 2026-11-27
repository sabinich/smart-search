from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from typing import BinaryIO, Iterator
from urllib.parse import urlsplit

from lxml import etree

from .description_text import split_description
from .normalize import UNKNOWN, sku_key, text_key, visible_text


class CatalogError(ValueError):
    pass


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "template"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "template"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def description_text(value):
    if not value:
        return ""
    if "<" not in value:
        return visible_text(value)[:4000]
    parser = TextOnly()
    parser.feed(value)
    parser.close()
    return visible_text(" ".join(parser.parts))[:4000]


_PRODUCT_HOSTS = frozenset({"store.softline.ru"})
_IMAGE_HOSTS = _PRODUCT_HOSTS | {"img.softline.com"}


def safe_url(value, *, hosts=_PRODUCT_HOSTS):
    try:
        parsed = urlsplit(value or "")
        if (parsed.scheme == "https" and parsed.hostname in hosts and parsed.username is None
                and parsed.password is None and parsed.port in (None, 443)):
            return parsed.geturl()
    except ValueError:
        pass
    return None


@dataclass(frozen=True)
class Category:
    category_id: str
    parent_id: str | None
    name: str
    root_id: str
    path: tuple[str, ...]


@dataclass(frozen=True)
class Offer:
    offer_id: str
    doc_key: str
    family_id: str | None
    title: str
    title_norm: str
    vendor: str
    vendor_code: str | None
    vendor_code_norm: str | None
    category_id: str
    kind: str
    available: bool
    price: Decimal | None
    currency: str
    url: str
    image_url: str | None
    description: str
    attributes: dict
    license_type: str | None
    duration: str | None
    platform: str | None
    raw_attributes: dict | None
    attribute_units: dict
    index_description: str
    purchase_terms: dict
    quality_status: str
    quality_details: dict


@dataclass(frozen=True)
class Feed:
    timestamp: str | None
    categories: dict[str, Category]
    offers: Iterator[Offer]


def field(attributes, name):
    values = attributes.get(name) or []
    return "|".join(dict.fromkeys(text_key(value) for value in values)) or None


def platform_field(attributes, title, kind):
    names = ["Совместимая архитектура/платформа"]
    if kind == "software":
        names.append("Платформа")
    values = (text_key(value) for name in names for value in attributes.get(name, ()))
    return "|".join(dict.fromkeys(value for value in values if value)) or None


def xml_parameters(element):
    attributes = {}
    units = {}
    for param in element.findall("param"):
        name = param.get("name")
        if name:
            attributes.setdefault(name, []).append(param.text)
            units.setdefault(name, []).append(param.get("unit"))
    return attributes, {name: seq for name, seq in units.items() if any(u is not None for u in seq)}


def xml_description(element):
    node = element.find("description")
    if node is None:
        return ""
    if not len(node):
        return node.text or ""
    # CDATA is usual in YML. Mixed XML content may also contain actual HTML children.
    return escape(node.text or "") + "".join(etree.tostring(child, encoding="unicode") for child in node)


def product_index_text(body, review):
    if review.description_mode == "composed":
        return review.summary[:4000]
    # A reviewed conflict can leave the seller's rejected numbers in free text.
    # Keep the original for display, but publish only supported facts in that case.
    disputed = (review.status in {"corrected", "conflicting", "unverified"}
                or review.capacity_status == "missing"
                or any(w["status"] == "out_of_scope" for w in review.warnings))
    if review.description_mode == "reconciled" and disputed:
        body = ""
    facts = []
    for claim in review.claims:
        if claim["field"] == "nominal_capacity_gb" and claim["status"] == "matched":
            facts.append(f"Номинальная ёмкость — {claim['value']} GB")
        elif claim["status"] == "verified":
            facts.append(f"{claim['field']} — {claim['value']}")
    return " · ".join(part for part in [body, *facts] if part)


def quality_details(review, title):
    details = {}
    # A plain declaration already has its source and value in the offer itself.
    claims = [
        claim for claim in review.claims
        if claim["status"] != "declared" or any(
            e["source"] not in {claim["field"], "attributes." + claim["field"]} or e["value"] != claim["value"]
            for e in claim["evidence"]
        )
    ]
    for key, value in (("claims", claims), ("warnings", review.warnings), ("blocked_fields", review.blocked_fields),
                       ("storage_class", review.storage_class), ("nominal_capacity_gb", review.nominal_capacity_gb)):
        if value:
            details[key] = value
    if review.capacity_status != "not_applicable":
        details["capacity_status"] = review.capacity_status
    if review.search_title != title:
        details["search_title"] = review.search_title
        details["search_title_norm"] = text_key(review.search_title)
    return details


def offer_from(element, categories):
    # The reconciler also exposes helpers for search rows and imports the feed field readers.
    from .catalog_quality import reconcile

    offer_id = element.get("id")
    title = visible_text(element.findtext("name"))
    category = visible_text(element.findtext("categoryId"))
    url = safe_url(element.findtext("url"))
    is_available = element.get("available")
    if not offer_id or not title or category not in categories or not url or is_available not in {"true", "false"}:
        raise CatalogError(f"invalid offer identity, URL, category or availability: {offer_id}")
    group = element.get("group_id")
    group_tag = visible_text(element.findtext("group_id"))
    if group and group_tag and group != group_tag:
        raise CatalogError(f"conflicting family ID: {offer_id}")
    group = group or group_tag or None
    raw_attributes, units = xml_parameters(element)
    price = element.findtext("price")
    try:
        amount = Decimal(price) if price else None
    except InvalidOperation as error:
        raise CatalogError(f"invalid price: {offer_id}") from error
    if amount is not None and not amount.is_finite():
        raise CatalogError(f"nonfinite price: {offer_id}")
    vendor_code = visible_text(element.findtext("vendorCode")) or None
    types = {text_key(v) for v in raw_attributes.get("Тип продукта", ())} - UNKNOWN - {""}
    kind = "hardware" if types == {"электроника"} else "software" if types == {"софт"} else "unknown"
    vendor = visible_text(element.findtext("vendor"))
    raw_body = xml_description(element)
    index_body, terms = split_description(raw_body)
    review = reconcile({
        "offer_id": offer_id, "family_id": group, "title": title, "vendor": vendor, "vendor_code": vendor_code,
        "vendor_code_norm": sku_key(vendor_code) or None, "category_id": category, "category_name": categories[category].name,
        "kind": kind, "attributes": raw_attributes, "attribute_units": units,
        "description": index_body, "index_description": index_body,
    })
    attributes = {name: values for name, values in review.attributes.items() if name not in review.blocked_fields}
    picture = safe_url(element.findtext("picture"), hosts=_IMAGE_HOSTS)
    return Offer(
        offer_id, f"family:{group}" if group else f"offer:{offer_id}", group, title, text_key(title),
        vendor, vendor_code, sku_key(vendor_code) or None, category,
        kind, is_available == "true", amount if amount and amount > 0 else None,
        {"RUR": "RUB"}.get(element.findtext("currencyId"), element.findtext("currencyId") or "RUB"),
        url, picture, description_text(raw_body), attributes,
        field(attributes, "Тип лицензии"), field(attributes, "Срок действия"),
        platform_field(attributes, title, kind), raw_attributes if raw_attributes != attributes else None,
        units, product_index_text(index_body, review), terms, review.status, quality_details(review, title),
    )


def category_tree(rows):
    results = {}

    def resolve(category_id, visiting):
        if category_id in results:
            return results[category_id]
        if category_id not in rows or category_id in visiting:
            raise CatalogError(f"missing or cyclic category parent: {category_id}")
        name, parent = rows[category_id]
        old = resolve(parent, visiting | {category_id}) if parent is not None else None
        node = Category(category_id, parent, name, old.root_id if old else category_id, (*old.path, name) if old else (name,))
        results[category_id] = node
        return node

    for category_id in rows:
        resolve(category_id, set())
    return results


def release(element):
    element.clear(keep_tail=True)
    parent = element.getparent()
    while element.getprevious() is not None:
        del parent[0]


def read_feed(source: str | Path | BinaryIO) -> Feed:
    parser = etree.iterparse(
        str(source) if isinstance(source, Path) else source,
        events=("start", "end"), tag=("yml_catalog", "category", "offers", "offer"),
        recover=False, load_dtd=False, no_network=True, resolve_entities=False,
    )
    rows = {}
    timestamp = None
    for event, element in parser:
        if event == "start" and element.tag == "yml_catalog":
            timestamp = element.get("date")
        if event == "end" and element.tag == "category":
            identity = element.get("id")
            if not identity or identity in rows:
                raise CatalogError(f"duplicate or missing category ID: {identity}")
            rows[identity] = (visible_text(element.text), element.get("parentId"))
            release(element)
        if event == "start" and element.tag == "offers":
            break
    else:
        raise CatalogError("offers container missing")
    categories = category_tree(rows)

    def offers():
        for event, element in parser:
            if event == "end" and element.tag == "offer":
                row = offer_from(element, categories)
                release(element)
                yield row

    return Feed(timestamp, categories, offers())
