"""Source-local identities and category overlays for streamed catalog imports."""

from dataclasses import replace
from hashlib import sha256
import re

from lxml import etree

from .feed import CatalogError, Feed, category_tree, offer_from, release
from .normalize import visible_text

DEFAULT_SOURCE = "softline"
_SOURCE_KEY = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_PREFIXES = {"offer": "o", "category": "c", "family": "f"}


def validate_import(source_key, mode):
    if not isinstance(source_key, str) or not _SOURCE_KEY.fullmatch(source_key):
        raise CatalogError("Invalid source_key: expected 1–32 lowercase letters, digits, underscores or hyphens")
    if mode not in ("snapshot", "upsert"):
        raise CatalogError("Invalid import mode: expected snapshot or upsert")


def public_id(source_key, entity_kind, local_id):
    if local_id is None or source_key == DEFAULT_SOURCE:
        return local_id
    prefix = _PREFIXES[entity_kind]
    digest = sha256(f"{source_key}\0{entity_kind}\0{local_id}".encode()).hexdigest()
    return f"{prefix}_{digest[:32]}"


def project_category(source_key, row):
    if source_key == DEFAULT_SOURCE:
        return row
    return replace(row, category_id=public_id(source_key, "category", row.category_id),
                   parent_id=public_id(source_key, "category", row.parent_id),
                   root_id=public_id(source_key, "category", row.root_id))


def project_offer(source_key, row):
    if source_key == DEFAULT_SOURCE:
        return row
    offer_id = public_id(source_key, "offer", row.offer_id)
    family_id = public_id(source_key, "family", row.family_id)
    return replace(row, offer_id=offer_id, family_id=family_id,
                   doc_key=f"family:{family_id}" if family_id else f"offer:{offer_id}",
                   category_id=public_id(source_key, "category", row.category_id))


def read_patch(source, existing_categories):
    """Read a partial category header, then parse offers against the merged tree."""
    parser = etree.iterparse(
        source, events=("start", "end"), tag=("yml_catalog", "category", "offers", "offer"),
        recover=False, load_dtd=False, no_network=True, resolve_entities=False,
    )
    supplied = {}
    timestamp = None
    for event, element in parser:
        if event == "start" and element.tag == "yml_catalog":
            timestamp = element.get("date")
        elif event == "end" and element.tag == "category":
            identity = element.get("id")
            if not identity or identity in supplied:
                raise CatalogError(f"duplicate or missing category ID: {identity}")
            supplied[identity] = (visible_text(element.text), element.get("parentId"))
            release(element)
        elif event == "start" and element.tag == "offers":
            break
    else:
        raise CatalogError("offers container missing")
    categories = category_tree({**existing_categories, **supplied})

    def offers():
        for event, element in parser:
            if event == "end" and element.tag == "offer":
                row = offer_from(element, categories)
                release(element)
                yield row

    return Feed(timestamp, categories, offers()), len(supplied)
