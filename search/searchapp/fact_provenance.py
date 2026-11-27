"""Expose the origin and permitted use of a fact for this particular offer."""

from .catalog_quality import MANUAL


def offer_claims(row, details):
    """Expand compact feed declarations when reading one card, without inflating the index."""
    raw = row["source"]["raw_attributes"] or {}
    units = row["source"]["attribute_units"] or {}
    blocked = set(details.get("blocked_fields", ()))
    claims = list(details.get("claims", ()))
    documented = {claim["field"] for claim in claims}
    for name, values in (row["attributes"] or {}).items():
        if name in blocked or name in documented:
            continue
        for value in values:
            evidence = []
            for index, original in enumerate(raw.get(name, ())):
                if original != value:
                    continue
                unit_list = units.get(name, ())
                unit = unit_list[index] if index < len(unit_list) else None
                item = {"source": "attributes." + name, "value": original, "position": index + 1}
                if unit:
                    item["unit"] = unit
                evidence.append(item)
            if evidence:
                claims.append({"field": name, "value": value, "status": "declared", "evidence": evidence})
    exposed = []
    for claim in claims:
        verified = claim["status"] == "verified" and any(e["source"] == MANUAL for e in claim["evidence"])
        if claim["field"] in blocked or not claim["evidence"]:
            policy = "reference_only"
        elif verified:
            policy = "verified_answer"
        else:
            policy = "qualified_answer"
        exposed.append({**claim, "offer_id": row["offer_id"], "scope": "sku", "retrieval_policy": policy})
    return exposed
