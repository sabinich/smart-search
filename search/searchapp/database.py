import gzip
import hashlib
from contextlib import ExitStack
from dataclasses import fields
from operator import attrgetter
from pathlib import Path

from psycopg import sql
from psycopg.types.json import Jsonb

from .catalog_source import DEFAULT_SOURCE, project_category, project_offer, read_patch, validate_import
from .feed import CatalogError, Category, Offer, read_feed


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


def _names(row_type):
    return [field.name for field in fields(row_type)]


def _columns(names, table=None):
    return sql.SQL(", ").join(sql.Identifier(table, name) if table else sql.Identifier(name) for name in names)


def stage(conn, target, name, row_type, rows, source_key, import_id=None):
    names = _names(row_type)
    if row_type is Category:
        extra = ["source_key", "local_category_id"]
    else:
        extra = ["source_key", "local_offer_id", "local_family_id", "origin_import_id"]
    conn.execute(sql.SQL("CREATE TEMP TABLE {} (LIKE {} INCLUDING DEFAULTS) ON COMMIT DROP").format(
        sql.Identifier(name), sql.Identifier(target),
    ))
    read_values = attrgetter(*names)
    count = 0
    with conn.cursor().copy(sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(name), _columns(names + extra))) as copy:
        for row in rows:
            if row_type is Category:
                projected = project_category(source_key, row)
                values = (*read_values(projected)[:-1], list(projected.path), source_key, row.category_id)
            else:
                projected = project_offer(source_key, row)
                values = tuple(Jsonb(value) if isinstance(value, dict) else value for value in read_values(projected))
                values += (source_key, row.offer_id, row.family_id, import_id)
            copy.write_row(values)
            count += 1
    return count


def _write_changes(conn, target, staging, changes, columns, key):
    mutable = [column for column in columns if column != key]
    assignments = sql.SQL(", ").join(sql.SQL("{} = {}").format(
        sql.Identifier(column), sql.Identifier("excluded", column),
    ) for column in mutable)
    conn.execute(sql.SQL("""
        INSERT INTO {target} ({columns})
        SELECT {staged} FROM {staging} AS f JOIN {changes} USING ({key})
        ON CONFLICT ({key}) DO UPDATE SET {assignments}
    """).format(target=sql.Identifier(target), columns=_columns(columns), staged=_columns(columns, "f"),
                staging=sql.Identifier(staging), changes=sql.Identifier(changes),
                key=sql.Identifier(key), assignments=assignments))


def _check_identities(conn, source_key):
    for table, key in (("feed_offers", "offer_id"), ("feed_categories", "category_id")):
        duplicate = conn.execute(sql.SQL("""
            SELECT {key} FROM {table} GROUP BY {key} HAVING count(*) > 1 LIMIT 1
        """).format(key=sql.Identifier(key), table=sql.Identifier(table))).fetchone()
        if duplicate:
            raise CatalogError(f"Duplicate or conflicting {key}: {duplicate[key]}")
        conn.execute(sql.SQL("CREATE UNIQUE INDEX ON {} ({})").format(sql.Identifier(table), sql.Identifier(key)))

    conn.execute("""
        CREATE TEMP TABLE feed_source_ids ON COMMIT DROP AS
        SELECT 'category' AS entity_kind, local_category_id AS local_id, category_id AS public_id FROM feed_categories
        UNION ALL SELECT 'offer', local_offer_id, offer_id FROM feed_offers
        UNION ALL SELECT DISTINCT 'family', local_family_id, family_id FROM feed_offers WHERE family_id IS NOT NULL
    """)
    conn.execute("""
        INSERT INTO catalog_source_ids(source_key, entity_kind, local_id, public_id)
        SELECT %s, entity_kind, local_id, public_id FROM feed_source_ids ON CONFLICT DO NOTHING
    """, (source_key,))
    conflict = conn.execute("""
        SELECT n.entity_kind, n.local_id FROM feed_source_ids n
        LEFT JOIN catalog_source_ids s USING (entity_kind, public_id)
        WHERE (s.source_key,s.local_id) IS DISTINCT FROM (%s::text,n.local_id)
        LIMIT 1
    """, (source_key,)).fetchone()
    if conflict:
        raise CatalogError(f"Conflicting public {conflict['entity_kind']} ID for {source_key}/{conflict['local_id']}")

    # Also protect rows inserted directly by a legacy writer after migration.
    owner = conn.execute("""
        SELECT 1 FROM feed_categories f JOIN catalog_categories c USING (category_id)
        WHERE c.source_key <> f.source_key
        UNION ALL
        SELECT 1 FROM feed_offers f JOIN catalog_offers o USING (offer_id)
        WHERE o.source_key <> f.source_key
        UNION ALL
        SELECT 1 FROM feed_source_ids f JOIN catalog_offers o ON o.doc_key = 'family:' || f.public_id
        WHERE f.entity_kind='family' AND o.source_key <> %s
        LIMIT 1
    """, (source_key,)).fetchone()
    if owner:
        raise CatalogError(f"A public ID for {source_key} is already in use by another source")


def _existing_categories(conn, source_key):
    rows = conn.execute("""
        SELECT coalesce(c.local_category_id,c.category_id) AS local_id, c.name,
               coalesce(p.local_category_id,p.category_id) AS parent_id
        FROM catalog_categories c LEFT JOIN catalog_categories p ON p.category_id=c.parent_id
        WHERE c.source_key=%s
    """, (source_key,))
    return {row["local_id"]: (row["name"], row["parent_id"]) for row in rows}


def import_catalog(conn, path, *, source_key=DEFAULT_SOURCE, mode="snapshot"):
    """Publish a complete source or overlay an upsert without removing its omissions."""
    validate_import(source_key, mode)
    with ExitStack() as stack:
        handle = stack.enter_context(Path(path).open("rb"))
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
        handle.seek(0)
        stream = stack.enter_context(gzip.GzipFile(fileobj=handle)) if handle.peek(2)[:2] == b"\x1f\x8b" else handle
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (IMPORT_LOCK,))
            if mode == "snapshot":
                feed = read_feed(stream)
                supplied_categories = len(feed.categories)
            else:
                feed, supplied_categories = read_patch(stream, _existing_categories(conn, source_key))
            return _publish_catalog(conn, feed, handle, digest, source_key, mode, supplied_categories)


def _collect_changes(conn, source_key, mode):
    category_fields = _names(Category)[1:]
    offer_fields = _names(Offer)[1:]
    document_fields = (
        "doc_key", "title", "title_norm", "vendor", "category_id", "kind", "available",
        "license_type", "duration", "platform", "attributes", "index_description", "quality_details",
    )
    conn.execute(sql.SQL("""
        CREATE TEMP TABLE feed_category_changes ON COMMIT DROP AS
        SELECT f.category_id FROM feed_categories f LEFT JOIN catalog_categories c USING (category_id)
        WHERE ROW({}) IS DISTINCT FROM ROW({})
    """).format(_columns(category_fields, "f"), _columns(category_fields, "c")))
    conn.execute(sql.SQL("""
        CREATE TEMP TABLE feed_offer_changes ON COMMIT DROP AS
        SELECT f.offer_id, o.doc_key AS old_doc_key, f.doc_key AS new_doc_key,
               (o.offer_id IS NULL OR (o.category_id, o.kind, o.available)
                   IS DISTINCT FROM (f.category_id, f.kind, f.available)) AS inventory_changed,
               ROW({}) IS DISTINCT FROM ROW({}) AS document_changed
        FROM feed_offers f LEFT JOIN catalog_offers o USING (offer_id)
        WHERE o.offer_id IS NULL OR ROW({}) IS DISTINCT FROM ROW({})
    """).format(_columns(document_fields, "f"), _columns(document_fields, "o"),
                _columns(offer_fields, "f"), _columns(offer_fields, "o")))
    if mode == "snapshot":
        conn.execute("""
            INSERT INTO feed_offer_changes
            SELECT o.offer_id, o.doc_key, NULL, true, true
            FROM catalog_offers o WHERE o.source_key=%s
              AND NOT EXISTS (SELECT 1 FROM feed_offers f WHERE f.offer_id=o.offer_id)
        """, (source_key,))
    conn.execute("CREATE UNIQUE INDEX ON feed_offer_changes (offer_id)")
    conn.execute("CREATE UNIQUE INDEX ON feed_category_changes (category_id)")


def _record_revision(conn, digest, source_key, mode, import_id, timestamp, changed):
    old = conn.execute("SELECT sha256 FROM catalog_snapshots ORDER BY imported_at DESC,sha256 DESC LIMIT 1").fetchone()
    other_sources = conn.execute("""
        SELECT EXISTS (SELECT 1 FROM catalog_sources WHERE source_key<>%s AND current_import_id IS NOT NULL) AS present
    """, (source_key,)).fetchone()["present"]
    if source_key == DEFAULT_SOURCE and mode == "snapshot" and not other_sources:
        revision = digest
    elif not changed and old:
        return old["sha256"]
    else:
        # A softline feed hash alone cannot identify a union or partial update.
        revision = hashlib.sha256(f"catalog-import:{import_id}:{source_key}:{mode}:{digest}".encode()).hexdigest()
    conn.execute("""
        INSERT INTO catalog_snapshots(sha256,source_date,offer_count,category_count,imported_at)
        SELECT %s,%s,(SELECT count(*) FROM catalog_offers),(SELECT count(*) FROM catalog_categories),clock_timestamp()
        ON CONFLICT (sha256) DO UPDATE SET imported_at=excluded.imported_at
    """, (revision, timestamp))
    return revision


def _publish_catalog(conn, feed, handle, digest, source_key, mode, supplied_categories):
    conn.execute("INSERT INTO catalog_sources(source_key) VALUES (%s) ON CONFLICT DO NOTHING", (source_key,))
    origin = conn.execute("""
        INSERT INTO catalog_source_imports(source_key,sha256,mode,source_date,offer_count,category_count)
        VALUES (%s,%s,%s,%s,0,%s) RETURNING import_id
    """, (source_key, digest, mode, feed.timestamp, supplied_categories)).fetchone()["import_id"]
    stage(conn, "catalog_categories", "feed_categories", Category, feed.categories.values(), source_key)
    offer_count = stage(conn, "catalog_offers", "feed_offers", Offer, feed.offers, source_key, origin)
    if mode == "snapshot" and not offer_count:
        raise ValueError("Refusing to publish an empty catalog snapshot")
    handle.seek(0)
    if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
        raise ValueError("Feed changed during import")
    _check_identities(conn, source_key)
    _collect_changes(conn, source_key, mode)
    field_changes = conn.execute("""
        SELECT count(*) FILTER (WHERE (o.price, o.currency) IS DISTINCT FROM (f.price, f.currency)) AS price,
               count(*) FILTER (WHERE o.available IS DISTINCT FROM f.available) AS availability,
               count(*) FILTER (WHERE o.url IS DISTINCT FROM f.url) AS url,
               count(*) FILTER (WHERE o.image_url IS DISTINCT FROM f.image_url) AS image,
               count(*) FILTER (WHERE (o.description, o.index_description, o.purchase_terms)
                             IS DISTINCT FROM (f.description, f.index_description, f.purchase_terms)) AS description
        FROM feed_offer_changes changed
        JOIN catalog_offers o USING (offer_id)
        JOIN feed_offers f USING (offer_id)
    """).fetchone()
    _write_changes(conn, "catalog_categories", "feed_categories", "feed_category_changes",
                   _names(Category) + ["source_key", "local_category_id"], "category_id")
    _write_changes(conn, "catalog_offers", "feed_offers", "feed_offer_changes",
                   _names(Offer) + ["source_key", "local_offer_id", "local_family_id", "origin_import_id"], "offer_id")
    if mode == "snapshot":
        conn.execute("""
            DELETE FROM catalog_offers o USING feed_offer_changes f
            WHERE o.offer_id=f.offer_id AND f.new_doc_key IS NULL AND o.source_key=%s
        """, (source_key,))
    _refresh_documents(conn)
    deleted_categories = 0
    if mode == "snapshot":
        deleted_categories = conn.execute("""
            DELETE FROM catalog_categories c WHERE c.source_key=%s
              AND NOT EXISTS (SELECT 1 FROM feed_categories f WHERE f.category_id=c.category_id)
        """, (source_key,)).rowcount
    change = conn.execute("""
        SELECT EXISTS (SELECT 1 FROM feed_category_changes) AS categories,
               EXISTS (SELECT 1 FROM feed_offer_changes) AS offers,
               EXISTS (SELECT 1 FROM feed_offer_changes WHERE inventory_changed) AS inventory
    """).fetchone()
    if change["categories"] or change["inventory"] or deleted_categories:
        conn.execute("REFRESH MATERIALIZED VIEW catalog_query_categories")
    conn.execute("UPDATE catalog_source_imports SET offer_count=%s WHERE import_id=%s", (offer_count, origin))
    conn.execute("UPDATE catalog_sources SET current_import_id=%s WHERE source_key=%s", (origin, source_key))
    revision = _record_revision(conn, digest, source_key, mode, origin, feed.timestamp,
                                bool(change["categories"] or change["offers"] or deleted_categories))
    documents = conn.execute("""
        SELECT count(*) AS total, count(*) FILTER (WHERE has_available) AS available FROM search_documents
    """).fetchone()
    conn.execute("""
        DROP TABLE pg_temp.feed_affected_documents, pg_temp.feed_category_changes, pg_temp.feed_offer_changes,
                   pg_temp.feed_source_ids, pg_temp.feed_categories, pg_temp.feed_offers
    """)
    return {"sha256": digest, "source_key": source_key, "mode": mode, "source_date": feed.timestamp,
            "field_changes": field_changes,
            "import_id": origin, "catalog_revision": revision, "offers": offer_count,
            "categories": supplied_categories, "documents": dict(documents)}


def _refresh_documents(conn):
    conn.execute("""
        CREATE TEMP TABLE feed_affected_documents ON COMMIT DROP AS
        SELECT old_doc_key AS doc_key FROM feed_offer_changes WHERE document_changed AND old_doc_key IS NOT NULL
        UNION SELECT new_doc_key FROM feed_offer_changes WHERE document_changed AND new_doc_key IS NOT NULL
        UNION SELECT o.doc_key FROM feed_category_changes f JOIN catalog_offers o USING (category_id)
    """)
    conn.execute("CREATE UNIQUE INDEX ON feed_affected_documents (doc_key)")
    if not conn.execute("SELECT 1 FROM feed_affected_documents LIMIT 1").fetchone():
        return
    conn.execute("ANALYZE feed_affected_documents")
    updated = conn.execute("""
        WITH representative AS (
            SELECT DISTINCT ON (o.doc_key)
                o.doc_key, coalesce(o.quality_details->>'search_title', o.title) AS title,
                coalesce(o.quality_details->>'search_title_norm', o.title_norm) AS title_norm,
                o.vendor, o.category_id, o.kind, array_to_string(c.path, ' / ') AS category_text,
                o.available AS has_available, o.license_type, o.duration, o.platform,
                o.attributes, o.index_description
            FROM feed_affected_documents a JOIN catalog_offers o USING (doc_key)
            JOIN catalog_categories c USING (category_id)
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
    removed = conn.execute("""
        DELETE FROM search_documents d USING feed_affected_documents a
        WHERE d.doc_key=a.doc_key AND NOT EXISTS (SELECT 1 FROM catalog_offers o WHERE o.doc_key=d.doc_key)
    """).rowcount
    if updated.rowcount or removed:
        conn.execute("SELECT refresh_catalog_title_terms()")
