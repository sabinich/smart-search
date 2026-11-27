import gzip
import hashlib
from contextlib import ExitStack
from dataclasses import fields
from operator import attrgetter
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from .feed import Category, Offer, read_feed


MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"
IMPORT_LOCK = 268047271


def migrate(conn):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK,))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY, sha256 text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        for path in sorted(MIGRATIONS.glob("[0-9]*.sql")):
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            current = conn.execute("SELECT sha256 FROM schema_migrations WHERE name = %s", (path.name,)).fetchone()
            if current and current["sha256"] != digest:
                raise RuntimeError(f"Migration already applied with a different digest: {path.name}")
            if not current:
                conn.execute(data.decode("utf-8"), prepare=False)
                conn.execute("INSERT INTO schema_migrations(name, sha256) VALUES (%s, %s)", (path.name, digest))


def stage(conn, target, name, row_type, rows):
    names = [field.name for field in fields(row_type)]
    cols = sql.SQL(", ").join(map(sql.Identifier, names))
    conn.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {} INCLUDING DEFAULTS) ON COMMIT DROP").format(sql.Identifier(name), sql.Identifier(target)))
    read_values = attrgetter(*names)
    count = 0
    with conn.cursor().copy(sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(name), cols)) as copy:
        for row in rows:
            values = read_values(row)
            if row_type is Category:
                values = [*values[:-1], list(row.path)]
            else:
                values = [Jsonb(value) if isinstance(value, dict) else value for value in values]
            copy.write_row(values)
            count += 1
    return count


def upsert(conn, target, staging, row_type, key):
    names = [field.name for field in fields(row_type)]
    cols = sql.SQL(", ").join(map(sql.Identifier, names))
    mutable = [sql.Identifier(name) for name in names if name != key]
    values = sql.SQL(", ").join(sql.SQL("{} = EXCLUDED.{}").format(name, name) for name in mutable)
    previous = sql.SQL(", ").join(sql.SQL("existing.{}").format(name) for name in mutable)
    supplied = sql.SQL(", ").join(sql.SQL("EXCLUDED.{}").format(name) for name in mutable)
    conn.execute(sql.SQL("""INSERT INTO {} AS existing ({}) SELECT {} FROM {} ON CONFLICT ({}) DO UPDATE SET {}
                          WHERE ROW({}) IS DISTINCT FROM ROW({})""").format(
        sql.Identifier(target), cols, cols, sql.Identifier(staging), sql.Identifier(key), values, previous, supplied
    ))


def import_catalog(conn, path):
    with ExitStack() as stack:
        handle = stack.enter_context(Path(path).open("rb"))
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
        handle.seek(0)
        stream = stack.enter_context(gzip.GzipFile(fileobj=handle)) if handle.peek(2)[:2] == b"\x1f\x8b" else handle
        return _publish_catalog(conn, read_feed(stream), handle, digest)


def _publish_catalog(conn, feed, handle, digest):
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK,))
        category_count = stage(conn, "catalog_categories", "feed_categories", Category, feed.categories.values())
        offer_count = stage(conn, "catalog_offers", "feed_offers", Offer, feed.offers)
        if not offer_count:
            raise ValueError("Refusing to publish an empty catalog")
        handle.seek(0)
        if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
            raise ValueError("Feed changed during import")
        conn.execute("CREATE UNIQUE INDEX ON feed_offers (offer_id)")
        conn.execute("CREATE UNIQUE INDEX ON feed_categories (category_id)")
        upsert(conn, "catalog_categories", "feed_categories", Category, "category_id")
        upsert(conn, "catalog_offers", "feed_offers", Offer, "offer_id")
        conn.execute("DELETE FROM catalog_offers AS o WHERE NOT EXISTS (SELECT 1 FROM feed_offers f WHERE f.offer_id = o.offer_id)")
        conn.execute("""
            WITH representative AS (
                SELECT DISTINCT ON (o.doc_key)
                    o.doc_key, coalesce(o.quality_details->>'search_title', o.title) AS title,
                    coalesce(o.quality_details->>'search_title_norm', o.title_norm) AS title_norm,
                    o.vendor, o.category_id, o.kind, array_to_string(c.path, ' / ') AS category_text,
                    o.available AS has_available, o.license_type, o.duration, o.platform,
                    o.attributes, o.index_description
                FROM catalog_offers o JOIN catalog_categories c USING (category_id)
                ORDER BY o.doc_key, o.available DESC, char_length(o.title), o.offer_id
            ), documents AS (
                SELECT r.*, concat_ws(' · ', title, vendor, category_text, license_type, duration, platform,
                    attributes->'Назначение'->>0, attributes->'Тип устройства'->>0,
                    attributes->'Форм-фактор'->>0, attributes->'Сертификаты и стандарты'->>0,
                    nullif(index_description, '')) AS document_text
                FROM representative r
            )
            INSERT INTO search_documents(doc_key,title,title_norm,vendor,category_id,category_text,
                kind,document_text,has_available,text_hash)
            SELECT doc_key,title,title_norm,vendor,category_id,category_text,kind,document_text,
                has_available,encode(sha256(convert_to(document_text,'UTF8')),'hex')
            FROM documents
            ON CONFLICT (doc_key) DO UPDATE SET title=EXCLUDED.title, title_norm=EXCLUDED.title_norm,
                vendor=EXCLUDED.vendor, category_id=EXCLUDED.category_id, category_text=EXCLUDED.category_text,
                kind=EXCLUDED.kind, document_text=EXCLUDED.document_text, has_available=EXCLUDED.has_available,
                text_hash=EXCLUDED.text_hash
            WHERE (search_documents.title,search_documents.title_norm,search_documents.vendor,
                   search_documents.category_id,search_documents.category_text,search_documents.kind,
                   search_documents.document_text,search_documents.has_available,search_documents.text_hash)
              IS DISTINCT FROM (EXCLUDED.title,EXCLUDED.title_norm,EXCLUDED.vendor,
                  EXCLUDED.category_id,EXCLUDED.category_text,EXCLUDED.kind,EXCLUDED.document_text,
                  EXCLUDED.has_available,EXCLUDED.text_hash)
        """)
        conn.execute("DELETE FROM search_documents d WHERE NOT EXISTS (SELECT 1 FROM catalog_offers o WHERE o.doc_key=d.doc_key)")
        conn.execute("DELETE FROM catalog_categories c WHERE NOT EXISTS (SELECT 1 FROM feed_categories f WHERE f.category_id=c.category_id)")
        conn.execute("SELECT refresh_catalog_title_terms()")
        conn.execute("REFRESH MATERIALIZED VIEW catalog_query_categories")
        conn.execute("""INSERT INTO catalog_snapshots(sha256,source_date,offer_count,category_count) VALUES (%s,%s,%s,%s)
                     ON CONFLICT (sha256) DO UPDATE SET imported_at=clock_timestamp()""",
                     (digest, feed.timestamp, offer_count, category_count))
        documents = conn.execute("SELECT count(*) AS total, count(*) FILTER (WHERE has_available) AS available FROM search_documents").fetchone()
    return {"sha256": digest, "offers": offer_count, "categories": category_count, "documents": dict(documents)}
