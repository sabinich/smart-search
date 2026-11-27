"""Publish one complete feed and its changed search vectors in a single transaction."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .catalog_source import DEFAULT_SOURCE, validate_import
from .config import Settings
from .database import IMPORT_LOCK, import_catalog
from .encoder import Encoder, refresh_vectors


COLUMNS = {"title", "vendor", "category", "license_type", "duration", "platform", "description", "vendor_code"}
DEFAULT_FIELDS = ["title", "vendor", "category", "license_type", "duration", "platform", "param:Назначение",
                  "param:Тип устройства", "param:Форм-фактор", "param:Сертификаты и стандарты", "description"]


def read_policy(path):
    if path is None:
        return None
    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or set(config) != {"version", "fields"} or config["version"] != 1:
        raise ValueError("Expected version 1 and a fields array")
    fields = config["fields"]
    if not isinstance(fields, list) or not 1 <= len(fields) <= 40:
        raise ValueError("Supply between 1 and 40 text fields")
    for name in fields:
        if not isinstance(name, str) or not (name in COLUMNS or
                (name.startswith("param:") and name[5:].strip() == name[5:] and 0 < len(name[5:]) <= 128)):
            raise ValueError(f"Unknown document field: {name!r}")
    if len(set(fields)) != len(fields) or "title" not in fields:
        raise ValueError("Fields must be unique and include title")
    return tuple(fields)


def apply_policy(conn, fields, source_key):
    expressions = []
    for name in fields:
        if name.startswith("param:"):
            expressions.append(sql.SQL("r.attributes -> {} ->> 0").format(sql.Literal(name[5:])))
        else:
            expressions.append(sql.Identifier("r", name))
    statement = sql.SQL("""
        WITH r AS (
          SELECT DISTINCT ON (o.doc_key) o.doc_key, coalesce(o.quality_details->>'search_title',o.title) title,
                 o.vendor, o.vendor_code, array_to_string(c.path,' / ') category, o.platform,
                 o.duration, o.license_type, nullif(o.index_description,'') description, o.attributes
          FROM catalog_offers o JOIN catalog_categories c USING (category_id)
          WHERE o.source_key = %s
          ORDER BY o.doc_key,o.available DESC,char_length(o.title),o.offer_id
        ), projection AS (SELECT r.doc_key,concat_ws(' · ', {}) AS body FROM r)
        UPDATE search_documents d SET document_text=p.body,text_hash=encode(sha256(convert_to(p.body,'UTF8')),'hex')
        FROM projection p WHERE d.doc_key=p.doc_key AND d.document_text IS DISTINCT FROM p.body
    """).format(sql.SQL(", ").join(expressions))
    conn.execute(statement, (source_key,))


def timestamp(raw):
    if not raw or not raw.strip():
        return None
    value = datetime.fromisoformat(raw.strip())
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def publish(conn, path, fields, *, encoder_factory, batch_size, max_removal, check=False,
            source_key=DEFAULT_SOURCE, mode="upsert", min_snapshot_offers=None):
    if not 0 <= max_removal <= 1 or not 1 <= batch_size <= 512:
        raise ValueError("max_removal must be 0..1 and batch_size 1..512")
    validate_import(source_key, mode)
    if min_snapshot_offers is not None and (
        mode != "snapshot" or type(min_snapshot_offers) is not int or min_snapshot_offers < 1
    ):
        raise ValueError("min_snapshot_offers requires snapshot mode and a positive integer")
    with conn.transaction(force_rollback=check):
        # Serializes the previous-generation read, the import, and all vector writes.
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK,))
        old = conn.execute("""
            SELECT source_date FROM catalog_source_imports
            WHERE source_key = %s AND nullif(btrim(source_date), '') IS NOT NULL
            ORDER BY import_id DESC LIMIT 1
        """, (source_key,)).fetchone()
        stored = conn.execute("SELECT vector_fields FROM catalog_sources WHERE source_key = %s", (source_key,)).fetchone()
        previous_fields = tuple(stored["vector_fields"] or DEFAULT_FIELDS) if stored else tuple(DEFAULT_FIELDS)
        selected_fields = previous_fields if fields is None else tuple(fields)
        policy_changed = selected_fields != previous_fields
        conn.execute("""
            CREATE TEMP TABLE previous_feed_offers ON COMMIT DROP AS
            SELECT offer_id, origin_import_id FROM catalog_offers WHERE source_key = %s
        """, (source_key,))
        conn.execute("""
            CREATE TEMP TABLE previous_feed_categories ON COMMIT DROP AS
            SELECT category_id, name, parent_id, root_id, path FROM catalog_categories WHERE source_key = %s
        """, (source_key,))
        imported = import_catalog(conn, path, source_key=source_key, mode=mode)
        if min_snapshot_offers is not None and imported["offers"] < min_snapshot_offers:
            raise ValueError(f"Snapshot offer minimum not met: {imported['offers']}/{min_snapshot_offers}")
        current_import = conn.execute("""
            SELECT i.import_id, i.source_date
            FROM catalog_sources s JOIN catalog_source_imports i
              ON (i.source_key, i.import_id) = (s.source_key, s.current_import_id)
            WHERE s.source_key = %s AND i.mode = %s
        """, (source_key, mode)).fetchone()
        source_date = current_import["source_date"]
        old_date = timestamp(old["source_date"]) if old else None
        new_date = timestamp(source_date)
        if old_date and new_date and new_date < old_date:
            raise ValueError("The supplied feed is older than the published snapshot")
        changes = conn.execute("""
            SELECT count(p.offer_id) AS previous,
                   count(*) FILTER (WHERE p.offer_id IS NULL) AS added,
                   count(*) FILTER (WHERE o.offer_id IS NULL) AS removed,
                   count(*) FILTER (WHERE p.offer_id IS NOT NULL AND o.offer_id IS NOT NULL
                                    AND p.origin_import_id IS DISTINCT FROM o.origin_import_id) AS updated
            FROM previous_feed_offers p FULL JOIN (
                SELECT offer_id, origin_import_id FROM catalog_offers WHERE source_key = %s
            ) o USING (offer_id)
        """, (source_key,)).fetchone()
        if mode == "snapshot" and changes["removed"] > changes["previous"] * max_removal:
            raise ValueError(f"Removal limit exceeded: {changes['removed']}/{changes['previous']}")
        categories_changed = conn.execute("""
            SELECT EXISTS (
                SELECT 1 FROM previous_feed_categories p FULL JOIN (
                    SELECT category_id, name, parent_id, root_id, path FROM catalog_categories WHERE source_key = %s
                ) c USING (category_id)
                WHERE p IS DISTINCT FROM c
            ) AS changed
        """, (source_key,)).fetchone()["changed"]
        catalog_changed = categories_changed or any(changes[key] for key in ("added", "updated", "removed"))
        if policy_changed or (catalog_changed and selected_fields != tuple(DEFAULT_FIELDS)):
            apply_policy(conn, selected_fields, source_key)
        rules = Jsonb(list(selected_fields))
        conn.execute("""
            UPDATE catalog_sources SET vector_fields = %s
            WHERE source_key = %s AND vector_fields IS DISTINCT FROM %s
        """, (rules, source_key, rules))
        rules_sha = hashlib.sha256(json.dumps(selected_fields, ensure_ascii=False).encode()).hexdigest()
        result = {**imported, "source_key": source_key, "mode": mode, "source_date": source_date,
                  "generation_key": f"{source_key}:{mode}:{imported['sha256']}", "changes": changes,
                  "rules_sha256": rules_sha}
        if check:
            return {**result, "status": "checked"}
        model = encoder_factory()
        vectors = refresh_vectors(conn, model, batch_size=batch_size, atomic=True, source_key=source_key)
        if vectors["missing_current"]:
            raise RuntimeError("Catalog still contains available documents without current embeddings")
        conn.execute("DROP TABLE pg_temp.previous_feed_offers, pg_temp.previous_feed_categories")
        return {**result, "model_id": model.model_id, "vectors": vectors, "status": "published",
                "reload_required": catalog_changed or policy_changed or vectors["processed"] > 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feed", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--source-key", default=DEFAULT_SOURCE)
    parser.add_argument("--mode", choices=["upsert", "snapshot"], default="upsert")
    parser.add_argument("--max-removal", type=float, default=0.15)
    parser.add_argument("--min-snapshot-offers", type=int)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--device", choices=["cpu","cuda"], default="cpu")
    parser.add_argument("--check", action="store_true", help="Verify the complete import and roll it back")
    args = parser.parse_args()
    settings = Settings.from_env()
    if not args.check and not settings.model_path:
        parser.error("Set SOFTLINE_MODEL_PATH to the verified E5 directory")
    started = time.monotonic()
    with psycopg.connect(settings.dsn, row_factory=dict_row) as conn:
        result = publish(conn, args.feed, read_policy(args.rules),
                         encoder_factory=lambda: Encoder(settings.model_path, args.device, settings.model_threads, lazy=True),
                         batch_size=args.batch_size, max_removal=args.max_removal, check=args.check,
                         source_key=args.source_key, mode=args.mode, min_snapshot_offers=args.min_snapshot_offers)
    print(json.dumps({**result,"seconds":round(time.monotonic()-started,3)}, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
