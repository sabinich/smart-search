"""Validate and import manually reviewed recommendation edges."""

import re
from datetime import date

from .database import IMPORT_LOCK


KEY = ("source_kind", "source_id", "relation", "target_kind", "target_id")
EVIDENCE = ("version", "reason", "source_url", "verified_on")
FIELDS = {*KEY, *EVIDENCE, "review_status"}
SOURCE_URL = re.compile(r"https://[A-Za-z0-9.-]+(?:[/?#][^\s\\]*)?")

FIND_ENDPOINTS = """
SELECT 'offer' AS kind, offer_id AS id FROM catalog_offers WHERE offer_id = ANY(%s::text[])
UNION
SELECT 'family', o.family_id FROM catalog_offers AS o
JOIN search_documents AS d USING (doc_key)
WHERE o.family_id = ANY(%s::text[]) AND o.doc_key = 'family:' || o.family_id
"""

FIND_EDGE = """
SELECT version, reason, source_url, verified_on FROM recommendation_verified_edges
WHERE (source_kind, source_id, relation, target_kind, target_id) = (%s, %s, %s, %s, %s)
FOR UPDATE
"""

WRITE_EDGE = """
INSERT INTO recommendation_verified_edges
    (source_kind, source_id, relation, target_kind, target_id, version, reason, source_url, verified_on)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (source_kind, source_id, relation, target_kind, target_id) DO UPDATE
SET version = EXCLUDED.version, reason = EXCLUDED.reason,
    source_url = EXCLUDED.source_url, verified_on = EXCLUDED.verified_on
WHERE recommendation_verified_edges.verified_on < EXCLUDED.verified_on
"""


def parse_reviewed_edges(document):
    if not isinstance(document, list) or not document:
        raise ValueError("Expected a nonempty JSON array of reviewed edges")
    rows = {}
    for number, record in enumerate(document, 1):
        if not isinstance(record, dict) or record.get("review_status") != "verified":
            raise ValueError(f"Row {number} requires review_status=verified")
        if set(record) != FIELDS or any(not isinstance(value, str) or not value.strip() for value in record.values()):
            raise ValueError(f"Row {number} requires exactly the documented nonempty string fields")
        fields = {key: value.strip() for key, value in record.items()}
        source_kind, source_id, relation, target_kind, target_id = key = tuple(fields[name] for name in KEY)
        if source_kind not in {"offer", "family"} or target_kind not in {"offer", "family"}:
            raise ValueError(f"Row {number} has an invalid endpoint kind")
        if (source_kind, source_id) == (target_kind, target_id):
            raise ValueError(f"Row {number} links an endpoint to itself")
        if relation not in {"topical", "compatible_with", "complements"}:
            raise ValueError(f"Row {number} has an unsupported relation")
        if relation != "topical" and (source_kind, target_kind) != ("offer", "offer"):
            raise ValueError(f"Row {number} requires exact offers on both ends")
        if not SOURCE_URL.fullmatch(fields["source_url"]):
            raise ValueError(f"Row {number} requires an HTTPS evidence URL")
        try:
            day = date.fromisoformat(fields["verified_on"])
        except ValueError:
            raise ValueError(f"Row {number} requires verified_on in YYYY-MM-DD format") from None
        if day.isoformat() != fields["verified_on"]:
            raise ValueError(f"Row {number} requires verified_on in YYYY-MM-DD format")
        if key in rows:
            raise ValueError(f"Row {number} repeats an edge key")
        rows[key] = (fields["version"], fields["reason"], fields["source_url"], day)
    return rows


def import_reviewed_edges(conn, rows, *, check=False):
    endpoints = {endpoint for key in rows for endpoint in (key[:2], key[3:])}
    offers = sorted(identifier for kind, identifier in endpoints if kind == "offer")
    families = sorted(identifier for kind, identifier in endpoints if kind == "family")
    changed = 0
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK,))
        known = {(row["kind"], row["id"]) for row in conn.execute(FIND_ENDPOINTS, (offers, families))}
        if missing := sorted(endpoints - known):
            raise ValueError("Unknown catalog endpoints: " + ", ".join(f"{kind}:{id_}" for kind, id_ in missing))
        for key, evidence in sorted(rows.items()):
            current = conn.execute(FIND_EDGE, key).fetchone()
            if current is not None:
                if tuple(current[field] for field in EVIDENCE) == evidence:
                    continue
                if evidence[-1] <= current["verified_on"]:
                    raise ValueError(f"Changing existing evidence requires a newer review date for {key}")
            if not check and conn.execute(WRITE_EDGE, (*key, *evidence)).rowcount != 1:
                raise ValueError(f"Edge changed during import: {key}")
            changed += 1
    return {"rows": len(rows), "changed": changed, "unchanged": len(rows) - changed, "check_only": check}
