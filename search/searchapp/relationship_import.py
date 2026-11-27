"""Preview and publish reviewed relationship revisions from an operator JSON file."""

import argparse
import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .config import Settings
from .database import IMPORT_LOCK
from .graph_import import FIND_ENDPOINTS, KEY, parse_reviewed_edges


_INPUT = (*KEY, "review_status", "reviewed_at", "reviewed_by", "source_ref", "source_url", "version", "reason")
_PINS = ("source_vendor", "source_vendor_code", "target_vendor", "target_vendor_code")
_WRITE = (*_INPUT, "expires_on", *_PINS, "source", "catalog_sha256", "plan_sha256")
_FIELD_LIMITS = {"reviewed_by": 128, "source_ref": 256, "source_id": 256, "target_id": 256,
                 "source_url": 2048, "version": 256, "reason": 1000}
_KEY_MATCH = "(" + ", ".join(KEY) + ") = (%s, %s, %s, %s, %s)"
_STAMP = "%Y-%m-%dT%H:%M:%SZ"


def _review_time(value):
    try:
        stamp = datetime.strptime(value, _STAMP)
    except ValueError:
        raise ValueError("reviewed_at must be a UTC timestamp in YYYY-MM-DDTHH:MM:SSZ format") from None
    if stamp.strftime(_STAMP) != value:
        raise ValueError("reviewed_at must be a UTC timestamp in YYYY-MM-DDTHH:MM:SSZ format")
    return stamp.date()


def parse_relationships(document):
    """Validate a manifest and normalize its edges into deterministic key order."""
    if not isinstance(document, dict) or set(document) != {"source", "relationships"}:
        raise ValueError("Expected an object with source and relationships")
    source, rows = document["source"], document["relationships"]
    if not isinstance(source, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", source):
        raise ValueError("source must be a stable lowercase namespace")
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty relationships array")

    parsed, legacy_checks = [], []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or set(row) - {"expires_on"} != set(_INPUT):
            raise ValueError(f"Relationship {number} requires exactly the documented fields")
        record = {field: row[field].strip() if isinstance(row[field], str) else "" for field in _INPUT}
        for field, value in record.items():
            if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
                raise ValueError(f"Relationship {number} requires a nonempty, single-line {field}")
            if len(value) > _FIELD_LIMITS.get(field, 64):
                raise ValueError(f"Relationship {number} has an oversized {field}")
        if record["review_status"] not in {"verified", "withdrawn"}:
            raise ValueError(f"Relationship {number} requires review_status=verified or withdrawn")
        reviewed_day = _review_time(record["reviewed_at"])
        expires = row.get("expires_on")
        if expires is not None:
            try:
                expiry_day = date.fromisoformat(expires)
            except (TypeError, ValueError):
                raise ValueError(f"Relationship {number} requires expires_on in YYYY-MM-DD format") from None
            if expiry_day.isoformat() != expires or expiry_day <= reviewed_day or record["review_status"] != "verified":
                raise ValueError(f"Relationship {number} requires expiry after review of a verified edge")
        legacy_checks.append({**{field: record[field] for field in (*KEY, "version", "reason", "source_url")},
                              "verified_on": reviewed_day.isoformat(), "review_status": "verified"})
        parsed.append({**record, "expires_on": expires})

    parse_reviewed_edges(legacy_checks)
    return source, tuple(sorted(parsed, key=lambda row: tuple(row[field] for field in KEY)))


def _stamp(value):
    return value.astimezone(timezone.utc).strftime(_STAMP)


def _preview(conn, batch):
    source, records = batch
    snapshot = conn.execute("""
        SELECT sha256, statement_timestamp() AS checked_at FROM catalog_snapshots
        ORDER BY imported_at DESC, sha256 DESC LIMIT 1
    """).fetchone()
    if not snapshot:
        raise ValueError("A catalog snapshot is required before reviewing relationships")

    endpoints = {(row[f"{side}_kind"], row[f"{side}_id"]) for row in records
                 if row["review_status"] == "verified" for side in ("source", "target")}
    offers = sorted(id_ for kind, id_ in endpoints if kind == "offer")
    families = sorted(id_ for kind, id_ in endpoints if kind == "family")
    known = {(row["kind"], row["id"]) for row in conn.execute(FIND_ENDPOINTS, (offers, families))}
    if missing := sorted(endpoints - known):
        raise ValueError("Unknown catalog endpoints: " + ", ".join(f"{kind}:{id_}" for kind, id_ in missing))
    pins = {row["offer_id"]: (row["vendor"], row["vendor_code"]) for row in conn.execute("""
        SELECT offer_id, nullif(vendor, '') AS vendor, nullif(vendor_code, '') AS vendor_code
        FROM catalog_offers WHERE offer_id = ANY(%s::text[])
    """, (offers,))}

    changes = []
    for record in records:
        key = tuple(record[field] for field in KEY)
        if record["reviewed_at"] > _stamp(snapshot["checked_at"]):
            raise ValueError(f"Future review timestamp for {key}")
        current = conn.execute(f"SELECT * FROM recommendation_relationship_current WHERE {_KEY_MATCH}", key).fetchone()
        previous = None
        if current:
            if current["source"] != source:
                raise ValueError(f"Relationship is owned by another source: {key}")
            stored = {field: current[field] for field in record}
            stored["reviewed_at"] = _stamp(current["reviewed_at"])
            stored["expires_on"] = current["expires_on"].isoformat() if current["expires_on"] else None
            previous = {"reviewed_at": stored["reviewed_at"], "plan_sha256": current["plan_sha256"]}
            if record == stored:
                changes.append({"action": "unchanged", "review": record, "previous": previous,
                                "identity": {field: current[field] for field in _PINS}})
                continue
            if record["reviewed_at"] <= stored["reviewed_at"]:
                raise ValueError(f"Changing or withdrawing a relationship requires a newer review timestamp: {key}")
        elif conn.execute(f"SELECT 1 FROM recommendation_verified_edges WHERE {_KEY_MATCH}", key).fetchone():
            raise ValueError(f"Relationship is owned by the legacy review workflow: {key}")

        if record["review_status"] == "withdrawn":
            if current is None:
                raise ValueError(f"Cannot withdraw an unknown managed relationship: {key}")
            action = "withdraw"
            identity = {field: current[field] for field in _PINS}
        else:
            action = "update" if current else "insert"
            values = tuple(value for side in ("source", "target") for value in (
                pins[record[f"{side}_id"]] if record[f"{side}_kind"] == "offer" else (None, None)
            ))
            identity = dict(zip(_PINS, values, strict=True))
        changes.append({"action": action, "review": record, "previous": previous, "identity": identity})

    plan = {"format": 1, "source": source, "catalog_sha256": snapshot["sha256"], "changes": changes}
    canonical = json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return {**plan, "plan_sha256": hashlib.sha256(canonical).hexdigest()}


def preview_relationships(conn, batch):
    """Inspect the catalog and history without writing or locking rows."""
    return _preview(conn, batch)


def apply_relationships(conn, batch, *, expected_sha256):
    """Recheck the approved plan under the catalog writer lock and append its revisions."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK,))
        plan = _preview(conn, batch)
        if expected_sha256 != plan["plan_sha256"]:
            raise ValueError("Relationship preview changed. Generate and review a fresh preview before applying")
        records = [{**change["review"], **change["identity"], "source": plan["source"],
                    "catalog_sha256": plan["catalog_sha256"], "plan_sha256": plan["plan_sha256"]}
                   for change in plan["changes"] if change["action"] != "unchanged"]
        if records:
            columns = ", ".join(_WRITE)
            params = ", ".join(f"%({field})s" for field in _WRITE)
            with conn.cursor() as cursor:
                cursor.executemany(f"INSERT INTO recommendation_relationship_revisions ({columns}) VALUES ({params})", records)
    return {**plan, "written": len(records)}


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("JSON contains duplicate fields")
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--apply", metavar="PLAN_SHA256", help="Publish only if the approved preview still matches")
    args = parser.parse_args()
    try:
        if args.apply is not None and not re.fullmatch(r"[0-9a-f]{64}", args.apply):
            raise ValueError("--apply requires the 64-character preview hash")
        batch = parse_relationships(json.loads(args.file.read_text(encoding="utf-8"), object_pairs_hook=_unique_fields))
        with psycopg.connect(Settings.from_env().dsn, row_factory=dict_row) as conn:
            if args.apply:
                result = apply_relationships(conn, batch, expected_sha256=args.apply)
            else:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                result = preview_relationships(conn, batch)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
