from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET
import os
import re

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
import pytest

from searchapp import database


@pytest.fixture
def db():
    dsn = os.getenv("CATALOG_SOURCES_TEST_DSN")
    if not dsn:
        pytest.skip("set CATALOG_SOURCES_TEST_DSN to a disposable pgvector PostgreSQL database")
    schema = sql.Identifier(f"source_test_{uuid4().hex}")
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            conn.execute(sql.SQL("SET search_path TO {}, public").format(schema))
            yield conn
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


@pytest.fixture
def feed(tmp_path):
    def result(name, offers, categories=(("1", "Root", None), ("2", "Leaf", "1")), *, picture=None):
        root = ET.Element("yml_catalog", date="2026-11-27T10:00:00")
        shop = ET.SubElement(root, "shop")
        cat = ET.SubElement(shop, "categories")
        for key, title, parent in categories:
            elem = ET.SubElement(cat, "category", id=key)
            if parent is not None:
                elem.set("parentId", parent)
            elem.text = title
        entries = ET.SubElement(shop, "offers")
        for key, title, family, category, price in offers:
            elem = ET.SubElement(entries, "offer", id=key, available="true")
            if family is not None:
                elem.set("group_id", family)
            for k, v in (("name", title), ("categoryId", category), ("price", price), ("vendor", "Acme"),
                         ("url", f"https://store.softline.ru/{key}")):
                ET.SubElement(elem, k).text = v
            if picture:
                ET.SubElement(elem, "picture").text = picture
        path = tmp_path / (name + ".xml")
        path.write_bytes(ET.tostring(root, encoding="utf-8"))
        return path
    return result


def get_offer(db, source, key):
    return db.execute("""
        SELECT offer_id, category_id, family_id, doc_key, title, price, origin_import_id, xmin::text AS version
        FROM catalog_offers WHERE source_key=%s AND coalesce(local_offer_id, offer_id)=%s
    """, (source, key)).fetchone()


def test_same_ids_and_file_sha_have_separate_source_ownership(db, feed):
    database.migrate(db)
    shared = feed("shared", [("sku", "Primary", "group", "2", "200")])
    a = database.import_catalog(db, shared)
    b = database.import_catalog(db, shared, source_key="partner")
    soft = get_offer(db, "softline", "sku")
    other = get_offer(db, "partner", "sku")
    assert a["sha256"] == b["sha256"] and a["import_id"] != b["import_id"]
    assert (soft["offer_id"], soft["category_id"], soft["family_id"], soft["doc_key"]) == (
        "sku", "2", "group", "family:group",
    )
    for field in ("offer_id", "category_id", "family_id"):
        assert other[field] != soft[field]
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", other[field])
    assert other["doc_key"] == f"family:{other['family_id']}"
    assert db.execute("SELECT count(*) AS n FROM search_documents").fetchone()["n"] == 2
    again = database.import_catalog(db, shared, source_key="partner")
    assert get_offer(db, "partner", "sku") == other
    assert again["catalog_revision"] == b["catalog_revision"] != a["catalog_revision"]
    assert db.execute("SELECT sha256 FROM catalog_snapshots ORDER BY imported_at DESC, sha256 DESC LIMIT 1").fetchone() == {
        "sha256": again["catalog_revision"],
    }
    assert db.execute("SELECT current_import_id FROM catalog_sources WHERE source_key='partner'").fetchone() == {
        "current_import_id": again["import_id"],
    }


def test_partial_patch_and_snapshot_update_only_their_documents_and_origins(db, feed):
    database.migrate(db)
    before = feed("before", [("a", "First", "shared", "2", "200"), ("b", "Replacement", "shared", "2", "300")])
    a = database.import_catalog(db, before)
    other = database.import_catalog(db, before, source_key="partner")
    other_offers = [get_offer(db, "partner", k) for k in ("a", "b")]

    def doc(key):
        return db.execute("""
            SELECT title, category_text, text_hash, xmin::text AS version FROM search_documents WHERE doc_key=%s
        """, (key,)).fetchone()

    initial = doc("family:shared")
    db.execute("""INSERT INTO search_vectors(doc_key, model_id, text_hash, embedding)
                  VALUES ('family:shared', 'test', %s, %s::vector)""", (initial["text_hash"], "[" + ",".join(["1"]*384) + "]"))
    before_vector = db.execute("SELECT xmin::text AS version, text_hash FROM search_vectors").fetchone()
    price_only = feed("prices", [("a", "First", "shared", "2", "400")], categories=())
    patch = database.import_catalog(db, price_only, mode="upsert")
    assert get_offer(db, "softline", "b")["origin_import_id"] == a["import_id"]
    assert get_offer(db, "softline", "a")["origin_import_id"] == patch["import_id"]
    assert doc("family:shared") == initial
    assert db.execute("SELECT xmin::text AS version, text_hash FROM search_vectors").fetchone() == before_vector

    moved = feed("moved", [("a", "First", "new", "2", "400")], categories=(("1", "Renamed", None),))
    changed = database.import_catalog(db, moved, mode="upsert")
    assert doc("family:shared")["title"] == "Replacement"
    assert doc("family:new")["title"] == "First"
    assert doc("family:shared")["category_text"] == "Renamed / Leaf"
    assert get_offer(db, "softline", "b")["origin_import_id"] == a["import_id"]
    assert get_offer(db, "softline", "a")["origin_import_id"] == changed["import_id"]
    assert get_offer(db, "partner", "a")["origin_import_id"] == other["import_id"]

    end = feed("end", [("a", "First", "new", "1", "400")], categories=(("1", "Renamed", None),))
    database.import_catalog(db, end)
    assert get_offer(db, "softline", "b") is None and doc("family:shared") is None
    assert db.execute("SELECT count(*) AS n FROM search_vectors").fetchone()["n"] == 0
    assert [get_offer(db, "partner", k) for k in ("a", "b")] == other_offers
    assert db.execute("SELECT count(*) AS n FROM catalog_categories WHERE source_key='partner'").fetchone()["n"] == 2


def test_migration_preserves_existing_legacy_ids_and_origin(db, feed, tmp_path, monkeypatch):
    previous = tmp_path / "legacy-migrations"
    previous.mkdir()
    for path in database.MIGRATIONS.glob("0[01]*.sql"):
        (previous / path.name).symlink_to(path)
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", previous)
        database.migrate(db)
    db.execute("INSERT INTO catalog_categories VALUES ('1', NULL, 'Legacy', '1', ARRAY['Legacy'])")
    db.execute("""INSERT INTO catalog_offers(offer_id, doc_key, family_id, title, title_norm, vendor,
                  category_id, kind, available, currency, url, description, attributes)
                  VALUES ('sku', 'family:old', 'old', 'Old', 'old', 'Acme', '1', 'hardware', true, 'RUB', 'legacy', '', '{}')""")
    db.execute("INSERT INTO catalog_snapshots(sha256,source_date,offer_count,category_count) VALUES (%s,'2026-11-01',1,1)", ("a"*64,))
    database.migrate(db)
    database.migrate(db)
    offer = get_offer(db, "softline", "sku")
    assert (offer["offer_id"], offer["family_id"], offer["category_id"]) == ("sku", "old", "1")
    assert db.execute("SELECT sha256 FROM catalog_source_imports WHERE import_id=%s", (offer["origin_import_id"],)).fetchone() == {"sha256": "a"*64}
    patch = feed("patch", [("new", "New", "old", "1", "999")], categories=())
    database.import_catalog(db, patch, mode="upsert")
    assert get_offer(db, "softline", "sku") == offer
    assert get_offer(db, "softline", "new")["doc_key"] == "family:old"


def test_invalid_category_and_reserved_id_fail_atomically(db, feed):
    from searchapp.feed import CatalogError

    database.migrate(db)
    original = feed("original", [("one", "First", None, "2", "200")])
    database.import_catalog(db, original, source_key="partner")
    original_id = get_offer(db, "partner", "one")["offer_id"]
    replacement = feed("replacement", [("two", "Second", None, "2", "200")])
    database.import_catalog(db, replacement, source_key="partner")
    assert get_offer(db, "partner", "one") is None

    conflict = feed("conflict", [(original_id, "Foreign", None, "2", "200")])
    with pytest.raises(CatalogError, match="Conflicting public offer"):
        database.import_catalog(db, conflict)
    isolated = feed("isolated", [("three", "Third", None, "2", "500")], categories=())
    with pytest.raises(CatalogError, match="invalid offer"):
        database.import_catalog(db, isolated, mode="upsert")

    assert db.execute("SELECT count(*) AS n FROM catalog_source_imports").fetchone()["n"] == 2
    database.import_catalog(db, original, source_key="partner")
    assert get_offer(db, "partner", "one")["offer_id"] == original_id


def test_noop_skips_derived_writes_and_source_policy_is_preserved(db, feed):
    database.migrate(db)
    path = feed("initial", [("sku", "First title", "family", "2", "200")])
    first = database.import_catalog(db, path)
    db.execute("""UPDATE catalog_sources SET vector_fields='["title","vendor"]' WHERE source_key='softline'""")
    checks = """
        SELECT (SELECT pg_relation_filenode('catalog_query_categories')) AS category_storage,
               (SELECT array_agg(xmin::text) FROM catalog_title_terms) AS term_versions,
               (SELECT sha256 FROM catalog_snapshots ORDER BY imported_at DESC, sha256 DESC LIMIT 1) AS revision
    """
    initial = db.execute(checks).fetchone()
    with db.transaction():
        again = database.import_catalog(db, path, mode="upsert")
        assert database.import_catalog(db, path, mode="upsert")["catalog_revision"] == again["catalog_revision"]
    assert db.execute(checks).fetchone() == initial
    assert initial["revision"] == first["sha256"] == again["catalog_revision"]
    assert db.execute("SELECT vector_fields FROM catalog_sources WHERE source_key='softline'").fetchone() == {
        "vector_fields": ["title", "vendor"],
    }


def test_changed_document_uses_native_vector_upsert(db, feed):
    from searchapp.encoder import refresh_vectors

    class Encoder:
        model_id = "test"
        inputs = []

        def encode(self, texts):
            self.inputs.extend(texts)
            return [[1.0] + [0.0] * 383 for _ in texts]

    def refresh(encoder):
        return refresh_vectors(db, encoder, batch_size=8, atomic=True)

    encoder = Encoder()
    database.migrate(db)
    full = feed("before", [("a", "Alpha", None, "2", "200"), ("b", "Beta", None, "2", "200")])
    database.import_catalog(db, full)
    assert refresh(encoder)["processed"] == 2
    versions = db.execute("SELECT doc_key, xmin::text AS version FROM search_vectors ORDER BY doc_key").fetchall()
    price_only = feed("prices", [("a", "Alpha", None, "2", "250")], categories=())
    database.import_catalog(db, price_only, mode="upsert")
    assert refresh(encoder)["processed"] == 0
    assert db.execute("SELECT doc_key, xmin::text AS version FROM search_vectors ORDER BY doc_key").fetchall() == versions
    image_only = feed("photos", [("a", "Alpha", None, "2", "250")], categories=(),
                      picture="https://img.softline.com/alpha.png")
    database.import_catalog(db, image_only, mode="upsert")
    assert refresh(encoder)["processed"] == 0
    assert db.execute("SELECT image_url FROM catalog_offers WHERE offer_id='a'").fetchone()["image_url"] == "https://img.softline.com/alpha.png"
    assert db.execute("SELECT doc_key, xmin::text AS version FROM search_vectors ORDER BY doc_key").fetchall() == versions
    changed = feed("titles", [("a", "Alpha version two", None, "2", "250")], categories=())
    database.import_catalog(db, changed, mode="upsert")
    assert refresh(encoder)["processed"] == 1
    assert len(encoder.inputs) == 3 and "Alpha version two" in encoder.inputs[-1]
    assert db.execute("""
        SELECT count(*) AS n FROM search_vectors v JOIN search_documents d USING(doc_key, text_hash)
        WHERE vector_dims(v.embedding)=384
    """).fetchone()["n"] == 2
    assert db.execute("SELECT xmin::text AS version FROM search_vectors WHERE doc_key='offer:b'").fetchone()["version"] == versions[1]["version"]


def test_migration_refuses_to_queue_exclusive_locks_behind_a_reader(db, tmp_path, monkeypatch):
    migrations = database.MIGRATIONS
    previous = tmp_path / "previous"
    previous.mkdir()
    for path in migrations.glob("0[01]*.sql"):
        (previous / path.name).symlink_to(path)
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", previous)
        database.migrate(db)

    schema = db.execute("SELECT current_schema() AS name").fetchone()["name"]
    with psycopg.connect(os.environ["CATALOG_SOURCES_TEST_DSN"]) as reader:
        reader.execute(sql.SQL("SET search_path TO {}, public").format(sql.Identifier(schema)))
        reader.execute("SELECT category_id FROM catalog_categories").fetchall()
        with pytest.raises(psycopg.errors.LockNotAvailable):
            database.migrate(db)
        reader.execute("SELECT offer_id FROM catalog_offers").fetchall()
    assert db.execute("SELECT to_regclass('catalog_sources') AS relation").fetchone()["relation"] is None
    database.migrate(db)
    assert db.execute("SELECT source_key FROM catalog_sources").fetchone()["source_key"] == "softline"


def test_upsert_adds_category_with_an_existing_parent(db, feed):
    database.migrate(db)
    initial = feed("initial", [("sku", "Title", None, "2", "200")])
    database.import_catalog(db, initial, source_key="partner")
    patch = feed("patch", [("other", "Other", None, "3", "200")], categories=(("3", "New leaf", "1"),))
    result = database.import_catalog(db, patch, source_key="partner", mode="upsert")
    assert result["categories"] == 1 and result["offers"] == 1
    assert db.execute("""
        SELECT c.path, p.local_category_id AS parent FROM catalog_categories c
        JOIN catalog_categories p ON p.category_id=c.parent_id
        WHERE c.source_key='partner' AND c.local_category_id='3'
    """).fetchone() == {"path": ["Root", "New leaf"], "parent": "1"}
    assert get_offer(db, "partner", "sku") is not None
