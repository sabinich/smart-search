"""Stream raw YML (including param units) to an atomically published local audit directory."""

import argparse
from collections import Counter, defaultdict
from dataclasses import fields
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from lxml import etree

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from searchapp.catalog_quality import reconcile
from searchapp.description_text import split_description
from searchapp.feed import category_tree, release, xml_description
from searchapp.normalize import UNKNOWN, text_key, visible_text


def _iter_rows(source, categories):
    definitions = {}
    for _, element in etree.iterparse(source, events=("end",), tag=("category", "offer"),
                                      load_dtd=False, no_network=True, resolve_entities=False):
        if element.tag == "category":
            key = element.get("id")
            if not key or key in definitions or categories:
                raise ValueError("missing, duplicate or late category")
            definitions[key] = (element.text or "", element.get("parentId"))
        else:
            if not categories:
                categories.update(category_tree(definitions))
            cat_id = element.findtext("categoryId")
            category = categories[cat_id]
            attrs, units = defaultdict(list), defaultdict(list)
            for p in element.findall("param"):
                name = p.get("name")
                if not name:
                    raise ValueError("unnamed XML param")
                attrs[name].append(p.text)
                units[name].append(p.get("unit"))
            types = {text_key(v) for v in attrs.get("Тип продукта", [])} - UNKNOWN - {""}
            kind = "hardware" if types == {"электроника"} else "software" if types == {"софт"} else "unknown"
            row = {key: element.findtext(tag) or "" for key, tag in
                   (("title", "name"), ("vendor", "vendor"), ("vendor_code", "vendorCode"))}
            row.update({k: visible_text(row[k]) for k in ("title", "vendor", "vendor_code")})
            row["description"] = xml_description(element)
            row["index_description"], _ = split_description(row["description"])
            row.update(offer_id=element.get("id"), category_name=category.name, kind=kind,
                       attributes=attrs, attribute_units=units)
            yield cat_id, row
        release(element)


def _line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _verify_indexes(rows):
    from searchapp.inventory_selection import InventorySelection
    from searchapp.offer_evidence_index import EvidenceIndex

    selector = InventorySelection(rows)
    evidence = EvidenceIndex(rows, selector)
    selected = {item.oid: item for items in selector.items.values() for item in items}
    indexed = {item.id: item for items in evidence.by_vendor.values() for item in items}
    errors = []
    checked = Counter()
    official = {}
    for row in rows:
        key = row["offer_id"]
        if row["vendor_code"] == "1108028" and text_key(row["vendor"]) == "ippon" and key in indexed:
            numbers = selected[key].numbers
            amounts = indexed[key].amounts
            official[key] = {"selector_w": [str(n) for n in numbers.get("эффективная мощность", ())],
                             "selector_va": [str(n) for n in numbers.get("выходная мощность", ())],
                             "evidence_w": sorted(amounts.get("w", ())), "evidence_va": sorted(amounts.get("va", ()))}
        if row["capacity_status"] == "not_applicable":
            continue
        expected = {float(row["nominal_capacity_gb"])} if row["capacity_status"] == "matched" else set()
        selector_gb = {float(n) for name, values in selected[key].numbers.items()
                       if name in {"емкость", "объем памяти", "емкость диска", "емкость накопителя"} for n in values}
        evidence_gb = set(indexed[key].amounts.get("gb", ())) if key in indexed else None
        for route, actual in (("inventory", selector_gb), ("evidence", evidence_gb)):
            checked[route] += 1
            if actual != expected:
                errors.append({"offer_id": key, "route": route, "expected": sorted(expected),
                               "actual": sorted(actual) if actual is not None else None})
    return {"hardware_rows": len(rows), "capacity_checks": checked, "disagreements": errors, "ippon": official}


def audit(xml, output, expected=136040, *, verify_indexes=False):
    xml, output = Path(xml), Path(output)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="." + output.name + "-", dir=output.parent))
    ids, categories = set(), {}
    total, body, by_kind, statuses, capacity = Counter(), Counter(), Counter(), Counter(), Counter()
    by_category, by_storage = defaultdict(Counter), defaultdict(Counter)
    warnings, warning_offers = Counter(), Counter()
    no_units, basis = Counter(), Counter()
    identities, varied = Counter(), set()
    first_title = {}
    hardware_rows = []
    try:
        with xml.open("rb") as source, (staging / "offers.jsonl.gz").open("xb") as raw:
            before = os.fstat(source.fileno())
            checksum = hashlib.file_digest(source, "sha256").hexdigest()
            source.seek(0)
            with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=3) as out:
                for cat_id, row in _iter_rows(source, categories):
                    result = reconcile(row)
                    if not result.offer_id or result.offer_id in ids:
                        raise ValueError(f"duplicate or missing offer ID {result.offer_id!r}")
                    ids.add(result.offer_id)
                    if verify_indexes and row["kind"] == "hardware":
                        projected = result.search_row(row)
                        projected.pop("attribute_units", None)
                        projected["category_id"] = cat_id
                        hardware_rows.append(projected)
                    total["offers"] += 1
                    by_kind[row["kind"]] += 1
                    statuses[result.status] += 1
                    capacity[result.capacity_status] += 1
                    by_category[cat_id]["offers"] += 1
                    by_category[cat_id][result.capacity_status] += 1
                    if result.storage_class:
                        by_storage[result.storage_class][result.capacity_status] += 1
                        stripped = reconcile({**row, "attribute_units": {}})
                        no_units[stripped.capacity_status] += 1
                        if stripped.nominal_capacity_gb != result.nominal_capacity_gb:
                            no_units["different_nominal"] += 1
                        if any(w["code"] == "capacity_unit_missing" for w in result.warnings):
                            basis["unitless_with_nominal" if result.nominal_capacity_gb else "unitless_without_nominal"] += 1
                        if result.nominal_capacity_gb:
                            claim = next(c for c in result.claims if c["field"] == "nominal_capacity_gb")
                            sources = sorted({e["source"].split(".")[0] for e in claim["evidence"]})
                            basis["+".join(sources)] += 1
                    has_body = bool(row["description"].strip())
                    body["present" if has_body else "missing"] += 1
                    if not has_body and result.summary:
                        body["composed_when_missing"] += 1
                    codes = [w["code"] for w in result.warnings]
                    warnings.update(codes)
                    warning_offers.update(set(codes))
                    key = (text_key(row["vendor"]), text_key(row["vendor_code"]))
                    if all(key):
                        identities[key] += 1
                        if first_title.setdefault(key, row["title"]) != row["title"]:
                            varied.add(key)
                    else:
                        total["incomplete_vendor_code_pair"] += 1
                    record = {f.name: getattr(result, f.name) for f in fields(result)}
                    record.update(category_id=cat_id, kind=row["kind"], has_body=has_body)
                    out.write((_line(record) + "\n").encode())
            after = os.fstat(source.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError("source changed during audit")
        if len(ids) != expected:
            raise ValueError(f"expected {expected} offers, found {len(ids)}")
        counts = ("matched", "missing", "conflicting")
        metrics = {
            "schema_version": 1, "xml_sha256": checksum, "xml_bytes": before.st_size, **total,
            "categories": len(categories), "categories_with_offers": len(by_category), "kind": by_kind,
            "body": body, "status": statuses, "capacity": {k: capacity[k] for k in (*counts, "not_applicable")},
            "capacity_by_storage_class": {k: {s: c[s] for s in counts} for k, c in by_storage.items()},
            "capacity_basis": {**basis, **{k: basis[k] for k in ("unitless_with_nominal", "unitless_without_nominal")}},
            "capacity_without_xml_units": {k: no_units[k] for k in (*counts, "different_nominal")},
            "warning_occurrences": warnings, "offers_by_warning": warning_offers,
            "repeated_vendor_code_pairs": sum(n > 1 for n in identities.values()),
            "vendor_code_pairs_with_multiple_titles": len(varied),
        }
        with (staging / "categories.jsonl").open("x", encoding="utf-8") as out:
            for key, c in sorted(categories.items()):
                measures = by_category[key]
                print(_line({"category_id": key, "name": c.name, "path": c.path,
                             **{k: measures[k] for k in ("offers", *counts, "not_applicable")}}), file=out)
        if verify_indexes:
            metrics["index_verification"] = _verify_indexes(hardware_rows)
        (staging / "stats.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        os.rename(staging, output)
        return metrics
    finally:
        if staging.exists():
            shutil.rmtree(staging)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("xml", type=Path)
    p.add_argument("output", type=Path, help="new directory for the complete audit")
    p.add_argument("--expect-count", type=int, default=136040)
    p.add_argument("--verify-indexes", action="store_true", help="also build both in-memory hardware indexes")
    args = p.parse_args()
    stats = audit(args.xml, args.output, args.expect_count, verify_indexes=args.verify_indexes)
    print(_line({k: stats[k] for k in ("offers", "categories", "body", "status", "capacity")}))

