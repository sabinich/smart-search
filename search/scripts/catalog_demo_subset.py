"""Export a bounded demo YML from a local catalog without modifying the source."""

import argparse
from collections import defaultdict
from contextlib import nullcontext
from decimal import Decimal, InvalidOperation
import gzip
import json
import os
from pathlib import Path
import tempfile

from lxml import etree

from searchapp.feed import category_tree, release
from searchapp.normalize import visible_text
from .refresh_catalog_feed import RefreshError, regular_file


def leaf_categories(container):
    rows = {}
    for row in container:
        if row.tag != "category":
            continue
        identity = row.get("id")
        name = visible_text(row.text)
        if not identity or identity in rows or not name:
            raise ValueError("Missing or duplicate category identity, or empty category name")
        rows[identity] = (name, row.get("parentId"))
    category_tree(rows)
    return rows.keys() - {parent for _, parent in rows.values()}, rows


def available_and_priced(offer):
    if offer.get("available") != "true":
        return False
    try:
        price = Decimal(offer.findtext("price") or "0")
    except InvalidOperation:
        return False
    return price.is_finite() and price > 0


def export_offers(events, offers, writer, leaves, categories, limit, pinned_offer_ids):
    candidates = defaultdict(lambda: ([], [], []))
    seen = set()
    for event, row in events:
        if event != "end":
            continue
        if row is offers:
            break
        if row.getparent() is not offers or row.tag != "offer":
            continue
        identity = row.get("id")
        category = visible_text(row.findtext("categoryId"))
        if not identity or identity in seen:
            raise ValueError("Missing or duplicate offer identity")
        if category not in categories:
            raise ValueError("Unknown offer category")
        seen.add(identity)
        pinned, preferred, others = candidates[category]
        priced = available_and_priced(row)
        if identity in pinned_offer_ids:
            if len(pinned) == limit:
                raise ValueError(f"More pinned offers than the limit for category {category}")
            bucket = pinned
        else:
            bucket = preferred if priced else others
        if len(bucket) < limit:
            bucket.append((etree.tostring(row, with_tail=False), priced))
        release(row)
    if missing := pinned_offer_ids - seen:
        raise ValueError("Pinned offer ID not found: " + ", ".join(sorted(missing)))

    counts = []
    priced_count = 0
    parser = etree.XMLParser(no_network=True, resolve_entities=False)
    with writer.element("offers", offers.attrib):
        for pinned, preferred, others in candidates.values():
            selected = (pinned + preferred + others)[:limit]
            counts.append(len(selected))
            for record, priced in selected:
                writer.write(etree.fromstring(record, parser), with_tail=False)
                priced_count += priced
    return {"offers": sum(counts), "categories": len(categories), "populated_categories": len(candidates),
            "populated_leaves": len(leaves & candidates.keys()),
            "populated_parents": len(candidates.keys() - leaves), "input_offers": len(seen),
            "max_offers_per_category": max(counts, default=0), "available_priced_offers": priced_count,
            "pinned_offer_ids": sorted(pinned_offer_ids)}


def write_subset(source, output, limit, pinned_offer_ids):
    events = iter(etree.iterparse(source, events=("start", "end"),
                                  load_dtd=False, no_network=True, resolve_entities=False))
    _, root = next(events)
    event, shop = next(events)
    if root.tag != "yml_catalog" or event != "start" or shop.tag != "shop":
        raise ValueError("Expected yml_catalog with one shop")
    dtd = root.getroottree().docinfo.internalDTD
    if dtd is not None and dtd.entities():
        raise ValueError("Catalog contains internal XML entities")
    categories = None
    result = None
    with etree.xmlfile(output, encoding="UTF-8") as writer:
        writer.write_declaration()
        with writer.element("yml_catalog", root.attrib), writer.element("shop", shop.attrib):
            for event, element in events:
                if event == "end" and element is shop:
                    break
                if element.getparent() is not shop:
                    continue
                if event == "start" and element.tag == "offers":
                    if categories is None or result is not None:
                        raise ValueError("Expected one offers section after categories")
                    result = export_offers(events, element, writer, leaves, categories, limit, pinned_offer_ids)
                    release(element)
                elif event == "end":
                    if element.tag == "categories":
                        if categories is not None:
                            raise ValueError("Duplicate categories section")
                        leaves, categories = leaf_categories(element)
                    writer.write(element, with_tail=False)
                    release(element)
    for event, element in events:
        if event == "start" and element.getparent() is root:
            raise ValueError("Expected exactly one shop")
    if result is None or not result["offers"]:
        raise ValueError("Catalog contains no offers")
    return result


def export(source, destination, *, limit=100, pinned_offer_ids=()):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    pinned_offer_ids = frozenset(pinned_offer_ids)
    if any(not isinstance(identity, str) or not identity.strip() for identity in pinned_offer_ids):
        raise ValueError("Pinned offer IDs must be nonempty strings")
    with regular_file(source) as incoming, tempfile.NamedTemporaryFile(dir=destination.parent) as staged:
        before = os.fstat(incoming.fileno())
        compressed = incoming.peek(2)[:2] == b"\x1f\x8b"
        with gzip.GzipFile(fileobj=incoming) if compressed else nullcontext(incoming) as stream:
            result = write_subset(stream, staged, limit, pinned_offer_ids)
        after = os.fstat(incoming.fileno())
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise ValueError("Source changed during demo export")
        staged.flush()
        os.link(staged.name, destination)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, help="New output path for the separate demo catalog")
    parser.add_argument("--limit", type=int, default=100, help="Max offers directly assigned to each category, from 1 to 100")
    parser.add_argument("--pin-offer-id", action="append", default=[],
                        help="Keep a source offer ID within its category limit. May be repeated.")
    args = parser.parse_args()
    try:
        result = export(args.source, args.destination, limit=args.limit, pinned_offer_ids=args.pin_offer_id)
    except (OSError, EOFError, ValueError, etree.XMLSyntaxError, RefreshError) as error:
        parser.exit(1, f"Demo export failed: {error}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
