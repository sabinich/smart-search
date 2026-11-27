"""Compare a customer YML catalog with the local PostgreSQL snapshot."""
import argparse
import gzip
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from lxml import etree
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from searchapp.config import Settings
from searchapp.description_text import split_description
from searchapp.feed import description_text, xml_description
from searchapp.normalize import UNKNOWN, sku_key, text_key, visible_text


OFFER_FIELDS = (
    "category_id", "available", "family_id", "doc_key", "price", "currency", "vendor",
    "vendor_code", "vendor_code_norm", "title", "kind",
)
COMMERCE = re.compile(
    r"(?<!\w)(?:reviews?|ratings?|feedback|orders?|purchases?|baskets?|carts?|"
    r"отзыв\w*|рейтинг\w*|заказ\w*|покупк\w*|корзин\w*)(?!\w)", re.IGNORECASE,
)


@dataclass
class RawCatalog:
    sha256: str
    bytes: int
    date: str | None = None
    offers: dict = field(default_factory=dict)
    categories: dict = field(default_factory=dict)
    counts: dict = field(default_factory=lambda: defaultdict(Counter))
    errors: dict = field(default_factory=lambda: defaultdict(list))


def attributes_hash(attributes):
    payload = json.dumps(attributes, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def url_origin(value):
    if not value or not value.strip():
        return "(missing)"
    try:
        parsed = urlsplit(value)
        return f"{parsed.scheme}://{parsed.hostname}" if parsed.scheme and parsed.hostname else "(relative or hostless)"
    except ValueError:
        return "(invalid)"


def read_offer(raw, element):
    counts = raw.counts
    identity = element.get("id")
    children = Counter(child.tag for child in element)
    counts["offer_children"].update(children)
    counts["offers_with_child"].update(children.keys())
    counts["offers_with_nonblank_child"].update({child.tag for child in element if (child.text or "").strip()})
    counts["offers_with_repeated_child"].update(tag for tag, n in children.items() if n > 1)
    counts["offer_attributes"].update(element.attrib.keys())
    picture = element.findtext("picture")
    counts["picture_url_origins"][url_origin(picture)] += 1
    counts["product_url_origins"][url_origin(element.findtext("url"))] += 1

    group_attr = element.get("group_id")
    group_tag = visible_text(element.findtext("group_id"))
    if group_attr and group_tag:
        group_source = "both_equal" if group_attr == group_tag else "conflict"
    else:
        group_source = "attribute_only" if group_attr else "tag_only" if group_tag else "neither"
    counts["group_sources"][group_source] += 1
    if group_source == "conflict":
        raw.errors["group_conflict"].append(identity)
    family_id = group_attr or group_tag or None

    attributes = defaultdict(list)
    units = defaultdict(list)
    retained_names = set()
    param_names = set()
    for param in element.findall("param"):
        raw_name = param.get("name", "")
        param_names.add(raw_name)
        name = visible_text(raw_name)
        value = visible_text(param.text)
        if raw_name:
            attributes[raw_name].append(param.text)
            units[raw_name].append(param.get("unit"))
        if name and value and text_key(value) not in UNKNOWN:
            retained_names.add(name)
    counts["offers_with_raw_param"].update(param_names)
    counts["offers_with_retained_param"].update(retained_names)
    product_types = dict.fromkeys(t for value in attributes.get("Тип продукта", ())
                                  if (t := text_key(value)) and t not in UNKNOWN)
    counts["product_type"]["|".join(product_types) or "(missing)"] += 1
    kind = {"электроника": "hardware", "софт": "software"}.get("|".join(product_types), "unknown")

    availability = element.get("available")
    counts["availability"][availability if availability is not None else "(missing)"] += 1
    if availability not in {"true", "false"}:
        raw.errors["invalid_availability"].append(identity)
    price_text = element.findtext("price")
    amount = None
    price_state = "missing"
    if price_text:
        try:
            price = Decimal(price_text)
            if not price.is_finite():
                raise InvalidOperation
            if price > 0:
                amount = price
                price_state = "positive"
            else:
                price_state = "zero" if price == 0 else "negative"
        except InvalidOperation:
            price_state = "invalid"
            raw.errors["invalid_price"].append(identity)
    counts[f"price_when_available_{availability}"][price_state] += 1

    currency = element.findtext("currencyId")
    counts["currency"][currency or "(missing)"] += 1
    vendor = visible_text(element.findtext("vendor"))
    vendor_code = visible_text(element.findtext("vendorCode")) or None
    title = visible_text(element.findtext("name"))
    counts["vendor"].update((vendor,) if vendor else ())
    counts[f"{kind}_coverage"].update(
        key for key, present in {
            "offers": True,
            "available": availability == "true",
            "grouped": family_id is not None,
            "with_vendor": bool(vendor),
            "with_vendor_code": vendor_code is not None,
            "with_positive_price": amount is not None,
            "with_retained_params": bool(retained_names),
            "with_description_text": bool((element.findtext("description") or "").strip()),
            "with_picture_text": bool((picture or "").strip()),
        }.items() if present
    )
    if not identity or identity in raw.offers:
        raw.errors["duplicate_or_missing_offer_id"].append(identity)
        return
    body = xml_description(element)
    _, purchase_terms = split_description(body)
    raw.offers[identity] = {
        "category_id": visible_text(element.findtext("categoryId")),
        "available": {"true": True, "false": False}.get(availability),
        "family_id": family_id,
        "doc_key": f"family:{family_id}" if family_id else f"offer:{identity}",
        "price": amount,
        "currency": "RUB" if currency in {None, "", "RUR"} else currency,
        "vendor": vendor,
        "vendor_code": vendor_code,
        "vendor_code_norm": sku_key(vendor_code) or None,
        "title": title,
        "kind": kind,
        "description_and_terms_sha256": attributes_hash([description_text(body), purchase_terms]),
        "attributes_sha256": attributes_hash(attributes),
        "attribute_units_sha256": attributes_hash({n: seq for n, seq in units.items() if any(u is not None for u in seq)}),
    }


def read_xml(path):
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        raw = RawCatalog(hashlib.file_digest(source, "sha256").hexdigest(), before.st_size)
        source.seek(0)
        if source.peek(2)[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=source) as stream:
                scan_xml(raw, stream)
        else:
            scan_xml(raw, source)
        after = os.fstat(source.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns
        ):
            raise ValueError("Feed changed while reading")
    resolve_taxonomy(raw)
    for identity, row in raw.offers.items():
        if row["category_id"] not in raw.categories:
            raw.errors["offer_category_missing"].append(identity)
    return raw


def scan_xml(raw, stream):
    parser = etree.iterparse(stream, events=("end",), no_network=True, load_dtd=False,
                             resolve_entities=False, recover=False, remove_comments=True, remove_pis=True)
    root = None
    for _, element in parser:
        parent = element.getparent()
        tag = element.tag
        raw.counts["xml_tags"][tag] += 1
        raw.counts["xml_attribute_names"].update(element.attrib.keys())
        if parent is None:
            root = tag
            raw.date = element.get("date")
        elif tag == "category" and parent.tag == "categories":
            identity = element.get("id")
            if not identity or identity in raw.categories:
                raw.errors["duplicate_or_missing_category_id"].append(identity)
            else:
                raw.categories[identity] = {
                    "name": visible_text(element.text), "parent_id": element.get("parentId"),
                }
            parent.remove(element)
        elif tag == "offer" and parent.tag == "offers":
            read_offer(raw, element)
            parent.remove(element)
    if root != "yml_catalog" or any(raw.counts["xml_tags"][tag] != 1 for tag in ("offers", "categories")):
        raise ValueError("Expected a YML catalog with one categories and one offers container")
    for prefix, counter in (
        ("tag", raw.counts["xml_tags"]),
        ("attribute", raw.counts["xml_attribute_names"]),
        ("param", raw.counts["offers_with_raw_param"]),
    ):
        for name, count in counter.items():
            words = re.sub(r"(?<=[a-z])(?=[A-Z])|[_:/-]", " ", name)
            if COMMERCE.search(words):
                raw.counts["commerce_markers"][f"{prefix}:{name}"] = count
    raw.counts.setdefault("commerce_markers", Counter())


def resolve_taxonomy(raw):
    for identity, row in raw.categories.items():
        ancestors = []
        seen = set()
        current = identity
        while current is not None and current in raw.categories and current not in seen:
            seen.add(current)
            ancestors.append(current)
            current = raw.categories[current]["parent_id"]
        if current is not None:
            issue = "category_cycle_affected" if current in seen else "category_missing_parent_affected"
            raw.errors[issue].append(identity)
        else:
            row["root_id"] = ancestors[-1]
            row["path"] = [raw.categories[node]["name"] for node in reversed(ancestors)]


def count_sample(values):
    values = list(values)
    return {"count": len(values), "sample": sorted(values, key=str)[:5]}


def compare_rows(expected, actual):
    seen = set()
    db_only = []
    mismatches = defaultdict(list)
    for identity, row in actual:
        seen.add(identity)
        if identity not in expected:
            db_only.append(identity)
            continue
        for name, value in expected[identity].items():
            if row.get(name) != value or name not in row:
                mismatches[name].append(identity)
    return {
        "matched_ids": len(seen.intersection(expected)),
        "raw_only": count_sample(expected.keys() - seen),
        "db_only": count_sample(db_only),
        "field_mismatches": {name: count_sample(ids) for name, ids in mismatches.items()},
    }


def lineage(raw, latest, matching):
    return {
        "sha256": raw.sha256, "bytes": raw.bytes, "source_date": raw.date,
        "latest_db_snapshot": latest, "snapshot_with_raw_sha256": matching,
        "current_snapshot_matches": bool(latest and latest["sha256"] == raw.sha256),
        "matched_snapshot_metadata_agrees": bool(matching and (
            matching["source_date"], matching["offer_count"], matching["category_count"]
        ) == (raw.date, len(raw.offers), len(raw.categories))),
    }


def catalog_structure(raw):
    direct = Counter()
    direct_available = Counter()
    families = defaultdict(list)
    active_lineage = set()
    roots = {key: Counter() for key, row in raw.categories.items() if row["parent_id"] is None}
    for row in raw.categories.values():
        if (root := row.get("root_id")) in roots:
            roots[root]["category_nodes"] += 1
    for row in raw.offers.values():
        category = row["category_id"]
        direct[category] += 1
        if row["available"]:
            direct_available[category] += 1
        if row["family_id"] is not None:
            families[row["family_id"]].append(row)
    for category, count in direct.items():
        current = category
        while current in raw.categories and current not in active_lineage:
            active_lineage.add(current)
            current = raw.categories[current]["parent_id"]
        if (root := raw.categories.get(category, {}).get("root_id")) in roots:
            roots[root]["offers"] += count
            roots[root]["available"] += direct_available[category]
    parents = {row["parent_id"] for row in raw.categories.values()}
    family_sizes = Counter(map(len, families.values()))
    codes = Counter(row["vendor_code_norm"] for row in raw.offers.values() if row["vendor_code_norm"])
    return {
        "taxonomy": {
            "categories": len(raw.categories),
            "roots": len(roots),
            "parent_links": sum(row["parent_id"] is not None for row in raw.categories.values()),
            "leaf_categories": len(raw.categories.keys() - parents),
            "depth_histogram_root_at_one": Counter(len(row["path"]) for row in raw.categories.values() if "path" in row),
            "categories_with_direct_offers": len(direct),
            "categories_with_direct_available_offers": len(direct_available),
            "categories_with_offers_in_subtree": len(active_lineage),
            "root_breakdown": [
                {"category_id": root, "name": raw.categories[root]["name"], "category_nodes": stats["category_nodes"],
                 "offers": stats["offers"], "available": stats["available"]}
                for root, stats in sorted(roots.items(), key=lambda item: (-item[1]["offers"], item[0]))
            ],
            "direct_category_breakdown": [
                {"category_id": key, "name": raw.categories.get(key, {}).get("name"),
                 "offers": count, "available": direct_available[key]}
                for key, count in sorted(direct.items(), key=lambda item: (-item[1], item[0]))
            ],
        },
        "families": {
            "distinct": len(families),
            "largest_offers": max(family_sizes, default=0),
            "size_histogram": family_sizes,
            "multiple_offers": sum(count for size, count in family_sizes.items() if size > 1),
            "has_available": sum(any(row["available"] for row in group) for group in families.values()),
            "crosses_category": sum(len({row["category_id"] for row in group}) > 1 for group in families.values()),
            "crosses_vendor": sum(len({row["vendor"] for row in group}) > 1 for group in families.values()),
            "crosses_kind": sum(len({row["kind"] for row in group}) > 1 for group in families.values()),
        },
        "vendors": {"distinct_nonblank": len(raw.counts["vendor"]), "top_ten": raw.counts["vendor"].most_common(10)},
        "normalized_vendor_codes": {"distinct": len(codes), "reused": sum(n > 1 for n in codes.values())},
    }


def compare_offers(conn, raw):
    with conn.cursor(name="catalog_audit_offers") as cursor:
        columns = ", ".join(OFFER_FIELDS)
        cursor.execute(f"""SELECT offer_id, {columns}, COALESCE(raw_attributes, attributes) AS original,
                          attribute_units, description, purchase_terms FROM catalog_offers""")

        def rows():
            for row in cursor:
                identity = row.pop("offer_id")
                row["attributes_sha256"] = attributes_hash(row.pop("original"))
                row["attribute_units_sha256"] = attributes_hash(row.pop("attribute_units"))
                row["description_and_terms_sha256"] = attributes_hash([row.pop("description"), row.pop("purchase_terms")])
                yield identity, row

        return compare_rows(raw.offers, rows())


def graph_stats(conn):
    structural = conn.execute("""
        SELECT source_kind, relation, target_kind, count(*) AS edges,
               count(DISTINCT source_id) AS distinct_sources,
               count(DISTINCT (attribute_name, target_id)) AS distinct_targets
        FROM recommendation_structural_edges
        GROUP BY source_kind, relation, target_kind ORDER BY relation, source_kind, target_kind
    """).fetchall()
    verified = conn.execute("""
        WITH endpoints AS (
            SELECT 'offer' AS kind, offer_id AS id, available FROM catalog_offers
            UNION ALL
            SELECT 'family', family_id, bool_or(available)
            FROM catalog_offers JOIN search_documents USING (doc_key)
            WHERE doc_key = 'family:' || family_id GROUP BY family_id
        )
        SELECT e.source_kind, e.relation, e.target_kind, count(*) AS edges,
               count(*) FILTER (WHERE s.id IS NOT NULL AND t.id IS NOT NULL) AS resolved,
               count(*) FILTER (WHERE s.available AND t.available) AS both_available
        FROM recommendation_verified_edges e
        LEFT JOIN endpoints s ON (s.kind, s.id) = (e.source_kind, e.source_id)
        LEFT JOIN endpoints t ON (t.kind, t.id) = (e.target_kind, e.target_id)
        GROUP BY e.source_kind, e.relation, e.target_kind ORDER BY e.relation, e.source_kind, e.target_kind
    """).fetchall()
    return {"structural": structural, "verified": verified}


def database_report(raw):
    settings = Settings.from_env()
    options = conninfo_to_dict(settings.dsn)
    addresses = {"127.0.0.1": "127.0.0.1", "localhost": "127.0.0.1", "::1": "::1"}
    address = addresses.get(options.get("host"))
    if not address or options.get("hostaddr") not in {None, address} or options.get("service"):
        raise ValueError("A loopback PostgreSQL DSN is required")

    with psycopg.connect(settings.dsn, hostaddr=address, row_factory=dict_row) as conn:
        conn.read_only = True
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        transaction = conn.execute("""
            SELECT current_setting('transaction_read_only') AS read_only,
                   current_setting('transaction_isolation') AS isolation
        """).fetchone()
        latest = conn.execute("SELECT * FROM catalog_snapshots ORDER BY imported_at DESC, sha256 LIMIT 1").fetchone()
        matching = conn.execute("SELECT * FROM catalog_snapshots WHERE sha256 = %s", (raw.sha256,)).fetchone()
        category_rows = conn.execute("SELECT * FROM catalog_categories").fetchall()
        categories = compare_rows(raw.categories, ((row.pop("category_id"), row) for row in category_rows))
        offers = compare_offers(conn, raw)

        documents = conn.execute("""
            SELECT kind, count(*) AS documents, count(*) FILTER (WHERE has_available) AS available
            FROM search_documents GROUP BY kind ORDER BY kind
        """).fetchall()
        document_checks = conn.execute("""
            WITH expected AS (
                SELECT doc_key, bool_or(available) AS available FROM catalog_offers GROUP BY doc_key
            )
            SELECT count(*) FILTER (WHERE d.doc_key IS NULL) AS missing,
                   count(*) FILTER (WHERE e.doc_key IS NULL) AS extra,
                   count(*) FILTER (WHERE e.available <> d.has_available) AS availability_mismatch
            FROM expected e FULL JOIN search_documents d USING (doc_key)
        """).fetchone()
        coverage = conn.execute("""
            SELECT kind, available, count(*) AS offers,
                   count(price) AS priced, count(family_id) AS grouped,
                   count(NULLIF(vendor, '')) AS vendor, count(vendor_code) AS vendor_code,
                   count(vendor_code_norm) AS normalized_vendor_code,
                   count(NULLIF(description, '')) AS description, count(image_url) AS image,
                   count(NULLIF(index_description, '')) AS index_description, count(quality_status) AS projected,
                   count(raw_attributes) AS changed_attributes,
                   count(*) FILTER (WHERE purchase_terms ? 'quantity_tiers') AS with_quantity_tiers,
                   count(license_type) AS license_type, count(duration) AS duration, count(platform) AS platform
            FROM catalog_offers GROUP BY kind, available ORDER BY kind, available DESC
        """).fetchall()
        vectors = conn.execute("""
            SELECT v.model_id, count(*) AS stored,
                   count(*) FILTER (WHERE d.has_available AND v.text_hash = d.text_hash) AS current_available
            FROM search_vectors v JOIN search_documents d USING (doc_key)
            GROUP BY v.model_id ORDER BY v.model_id
        """).fetchall()
        analytics = conn.execute("""
            SELECT (SELECT count(*) FROM analytics_order_links) AS order_links,
                   (SELECT count(*) FROM analytics_order_statuses) AS order_statuses
        """).fetchone()
        data_tables = conn.execute("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = current_schema() AND table_name ~* '(review|rating|basket|cart|order|purchase)'
            ORDER BY table_name
        """).fetchall()
        graph = graph_stats(conn)
    return {
        "transaction": transaction, "lineage": lineage(raw, latest, matching),
        "offers_comparison": offers, "categories_comparison": categories,
        "coverage": coverage, "documents_by_kind": documents, "document_checks": document_checks,
        "vectors_by_model": vectors, "graph": graph, "analytics": analytics,
        "commerce_tables": [row["table_name"] for row in data_tables],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feed", type=Path, required=True)
    args = parser.parse_args()
    try:
        raw = read_xml(args.feed)
    except (OSError, ValueError, etree.XMLSyntaxError) as error:
        print(f"Could not read customer XML ({type(error).__name__}).", file=sys.stderr)
        return 1
    report = {
        "feed_name": args.feed.name,
        "raw": {"offers": len(raw.offers), **catalog_structure(raw), **raw.counts},
        "raw_errors": {name: count_sample(ids) for name, ids in raw.errors.items()},
    }
    try:
        database = database_report(raw)
    except (OSError, ValueError, RuntimeError, psycopg.Error) as error:
        # Connection errors may contain connection options. Log only the exception type.
        report["raw_lineage"] = {"sha256": raw.sha256, "bytes": raw.bytes, "source_date": raw.date}
        report["database_error"] = type(error).__name__
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 1
    report["database"] = database
    report["picture_coverage"] = {
        "offers_with_nonblank_xml_picture": raw.counts["offers_with_nonblank_child"]["picture"],
        "offers_with_db_image_url": sum(row["image"] for row in database["coverage"]),
    }
    references_match = all(
        not diff["raw_only"]["count"] and not diff["db_only"]["count"] and not diff["field_mismatches"]
        for diff in (database["offers_comparison"], database["categories_comparison"])
    )
    report["raw_to_database_matches"] = (
        not raw.errors and references_match and database["lineage"]["current_snapshot_matches"]
        and database["lineage"]["matched_snapshot_metadata_agrees"]
        and not any(database["document_checks"].values())
        and all(row["offers"] == row["projected"] for row in database["coverage"])
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True, default=str))
    return 0 if report["raw_to_database_matches"] else 2


if __name__ == "__main__":
    sys.exit(main())
