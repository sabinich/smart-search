import json
import os
from uuid import uuid4
from xml.etree import ElementTree as ET

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
import pytest

from searchapp.database import migrate
from searchapp.refresh_catalog import DEFAULT_FIELDS, publish, read_policy


@pytest.fixture
def databases():
    dsn = os.getenv("CATALOG_REFRESH_TEST_DSN")
    if not dsn:
        pytest.skip("CATALOG_REFRESH_TEST_DSN must point at a disposable PostgreSQL database")
    schema = sql.Identifier("refresh_test_" + uuid4().hex)
    set_path = sql.SQL("SET search_path TO {}, public").format(schema)
    with (
        psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as writer,
        psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as reader,
    ):
        writer.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            writer.execute(set_path)
            reader.execute(set_path)
            migrate(writer)
            yield writer, reader
        finally:
            writer.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def feed(tmp_path, date, rows, suffix, *, price="100", rating=None):
    root = ET.Element("yml_catalog")
    if date is not None:
        root.set("date", f"2026-10-{date:02d} 12:00" if isinstance(date, int) else date)
    shop = ET.SubElement(root, "shop")
    ET.SubElement(ET.SubElement(shop, "categories"), "category", id="1").text = "Мониторы"
    offers = ET.SubElement(shop, "offers")
    for offer_id, title in rows:
        offer = ET.SubElement(offers, "offer", id=offer_id, available="true")
        for tag, value in {
            "name": title, "vendor": "Aster", "vendorCode": f"CAT-RF-{offer_id}",
            "categoryId": "1", "price": price, "currencyId": "RUB",
            "url": f"https://store.softline.ru/test/{offer_id}",
            "description": "Монитор для рабочего места.",
        }.items():
            ET.SubElement(offer, tag).text = value
        ET.SubElement(offer, "param", name="Тип продукта").text = "Электроника"
        if rating is not None:
            ET.SubElement(offer, "param", name="Рейтинг").text = rating
    path = tmp_path / (suffix + ".xml")
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


class FixtureEncoder:
    model_id = "fixture:e5-384"

    def encode(self, texts):
        return [[1.0] + [0.0] * 383 for _ in texts]


def visible_state(conn, tables=("catalog_offers", "search_documents", "search_vectors", "catalog_snapshots",
                               "catalog_categories", "catalog_title_terms", "catalog_query_categories",
                               "catalog_source_imports", "catalog_sources")):
    return {
        table: conn.execute(
            sql.SQL("SELECT row_to_json(row)::text FROM {} row ORDER BY 1").format(sql.Identifier(table))
        ).fetchall()
        for table in tables
    }


def apply(conn, path, *, encoder_factory=FixtureEncoder, check=False, cap=0.15, rules=None,
          source_key="softline", mode="snapshot"):
    return publish(conn, path, read_policy(rules), encoder_factory=encoder_factory,
                   batch_size=1, max_removal=cap, check=check, source_key=source_key, mode=mode)


@pytest.fixture
def revisions(tmp_path, databases):
    writer, reader = databases
    old = feed(tmp_path, 10, [("501", "Монитор Aster Alpha"), ("502", "Монитор Aster Beta")], "old")
    changed = feed(tmp_path, 11, [("501", "Монитор Aster Alpha Pro"), ("503", "Монитор Aster Gamma")], "changed")
    assert apply(writer, old)["vectors"] == {"processed": 2, "skipped": 0, "missing_current": 0}
    return writer, reader, changed


def test_check_rolls_back_offer_removal_snapshot_and_projection(revisions, tmp_path):
    writer, reader, changed = revisions
    before = visible_state(reader)
    rules = tmp_path / "rules.json"
    rules.write_text('{"version":1,"fields":["title","vendor_code"]}')

    def fail_if_called():
        pytest.fail("--check must not load the encoder")

    result = apply(writer, changed, cap=0.5, check=True, rules=rules, encoder_factory=fail_if_called)
    assert result["status"] == "checked"
    assert result["changes"] == {"previous": 2, "added": 1, "removed": 1, "updated": 1}
    assert "reload_required" not in result
    assert visible_state(reader) == before


def test_snapshot_offer_floor_rolls_back_before_encoding(revisions):
    writer, reader, changed = revisions
    before = visible_state(reader)
    with pytest.raises(ValueError, match="Snapshot offer minimum"):
        publish(writer, changed, None, encoder_factory=lambda: pytest.fail("must not encode"),
                batch_size=1, max_removal=1, min_snapshot_offers=3, mode="snapshot")
    assert visible_state(reader) == before


def test_refresh_diff_separates_display_and_index_fields(revisions, tmp_path):
    writer, reader, _ = revisions
    updated = feed(tmp_path, 11, [("501", "Монитор Aster Alpha")], "details", price="350")
    root = ET.parse(updated)
    offer = root.find(".//offer")
    ET.SubElement(offer, "picture").text = "https://img.softline.com/example/501.png"
    offer.find("description").text = "Монитор с новой панелью."
    root.write(updated, encoding="utf-8")
    before = visible_state(reader)
    result = apply(writer, updated, check=True, mode="upsert")
    assert result["field_changes"] == {"price": 1, "availability": 0, "url": 0, "image": 1, "description": 1}
    assert visible_state(reader) == before


def test_embedding_failure_after_first_batch_rolls_back_everything(revisions):
    writer, reader, changed = revisions
    before = visible_state(reader)
    concurrent_tables = ("catalog_offers", "search_vectors", "catalog_snapshots")

    class FailSecondBatch(FixtureEncoder):
        calls = 0

        def encode(self, texts):
            self.calls += 1
            if self.calls == 2:
                current = writer.execute("""
                    SELECT count(*) AS n FROM search_vectors v JOIN search_documents d USING (doc_key)
                    WHERE v.text_hash = d.text_hash
                """).fetchone()
                assert current["n"] == 1  # The first batch has written inside the transaction.
                assert visible_state(reader, concurrent_tables) == {
                    table: before[table] for table in concurrent_tables
                }
                raise RuntimeError("encoding interrupted")
            return super().encode(texts)

    with pytest.raises(RuntimeError, match="encoding interrupted"):
        apply(writer, changed, cap=0.5, encoder_factory=FailSecondBatch)
    assert visible_state(reader) == before


def test_success_publishes_current_vectors_and_retry_is_noop_for_reload(revisions, tmp_path):
    writer, reader, changed = revisions
    rules = tmp_path / "rules.json"
    rules.write_text('{"version":1,"fields":["title","vendor_code"]}')
    result = apply(writer, changed, cap=0.5, rules=rules)
    assert result["status"] == "published" and result["reload_required"] is True
    assert result["vectors"] == {"processed": 2, "skipped": 0, "missing_current": 0}
    assert reader.execute("SELECT offer_id FROM catalog_offers ORDER BY offer_id").fetchall() == [
        {"offer_id": "501"}, {"offer_id": "503"},
    ]
    texts = reader.execute("""
        SELECT d.document_text FROM search_documents d JOIN search_vectors v USING (doc_key)
        WHERE d.text_hash = v.text_hash AND v.model_id = %s ORDER BY d.doc_key
    """, (FixtureEncoder.model_id,)).fetchall()
    assert texts == [
        {"document_text": "Монитор Aster Alpha Pro · CAT-RF-501"},
        {"document_text": "Монитор Aster Gamma · CAT-RF-503"},
    ]
    retry = apply(writer, changed, rules=rules)
    assert retry["reload_required"] is False and retry["vectors"]["processed"] == 0


def test_rejected_removal_and_stale_feed_do_not_change_catalog(revisions, tmp_path):
    writer, reader, changed = revisions
    before = visible_state(reader)
    with pytest.raises(ValueError, match="Removal limit exceeded: 1/2"):
        apply(writer, changed)
    assert visible_state(reader) == before
    stale = feed(tmp_path, 9, [("501", "Монитор Aster Alpha"), ("502", "Монитор Aster Beta")], "stale")
    with pytest.raises(ValueError, match="older than the published snapshot"):
        apply(writer, stale, check=True)
    assert visible_state(reader) == before


def test_per_source_snapshot_threshold_and_date(revisions, tmp_path):
    writer, reader, changed = revisions
    partner = feed(tmp_path, 21, [("501", "Монитор Partner One"), ("502", "Монитор Partner Two")], "partner")
    apply(writer, partner, source_key="partner")
    before = visible_state(reader)
    with pytest.raises(ValueError, match="Removal limit exceeded: 1/2"):
        apply(writer, changed)
    assert visible_state(reader) == before
    result = apply(writer, changed, cap=0.5)
    assert result["source_key"] == "softline"
    assert result["generation_key"] == "softline:snapshot:" + result["sha256"]
    assert result["changes"] == {"previous": 2, "added": 1, "removed": 1, "updated": 1}
    assert reader.execute("SELECT count(*) AS n FROM catalog_offers WHERE source_key='partner'").fetchone()["n"] == 2


def test_price_and_rating_upserts_keep_existing_vectors_and_other_source_rules(revisions, tmp_path):
    writer, reader, _ = revisions
    partner = feed(tmp_path, 15, [("501", "Монитор Partner One")], "partner")
    partner_rules = tmp_path / "partner-rules.json"
    partner_rules.write_text('{"version":1,"fields":["title","vendor_code"]}')
    apply(writer, partner, source_key="partner", rules=partner_rules)
    writer.execute("""
        DELETE FROM search_vectors v USING catalog_offers o
        WHERE v.doc_key=o.doc_key AND o.source_key='partner'
    """)
    own_vectors = visible_state(reader, ("search_vectors",))
    partner_before = reader.execute("""
        SELECT d.document_text, d.text_hash FROM search_documents d JOIN catalog_offers o USING (doc_key)
        WHERE o.source_key='partner'
    """).fetchone()

    def fail_encoding():
        class NoEncoding(FixtureEncoder):
            def encode(self, texts):
                pytest.fail("price or rating upsert must not encode the old or partner documents")
        return NoEncoding()

    delta = feed(tmp_path, 12, [("501", "Монитор Aster Alpha")], "price", price="399")
    published = apply(writer, delta, mode="upsert", encoder_factory=fail_encoding)
    assert published["changes"] == dict(previous=2, added=0, updated=1, removed=0)
    assert published["vectors"]["processed"] == 0
    assert published["generation_key"] == "softline:upsert:" + published["sha256"]
    rating = feed(tmp_path, 13, [("501", "Монитор Aster Alpha")], "rating", price="399", rating="4.7")
    review = apply(writer, rating, mode="upsert", encoder_factory=fail_encoding)
    assert review["changes"]["updated"] == 1 and review["vectors"]["processed"] == 0
    assert reader.execute("""
        SELECT attributes -> 'Рейтинг' AS rating FROM catalog_offers
        WHERE source_key='softline' AND local_offer_id='501'
    """).fetchone()["rating"] == ["4.7"]
    assert visible_state(reader, ("search_vectors",)) == own_vectors
    assert reader.execute("""
        SELECT d.document_text, d.text_hash FROM search_documents d JOIN catalog_offers o USING (doc_key)
        WHERE o.source_key='partner'
    """).fetchone() == partner_before
    assert reader.execute("""
        SELECT price FROM catalog_offers WHERE source_key='softline' AND local_offer_id='501'
    """).fetchone()["price"] == 399
    assert reader.execute("SELECT count(*) AS n FROM catalog_offers WHERE source_key='softline'").fetchone()["n"] == 2


def test_reuses_custom_policy_and_explicit_default_resets_untouched_offer(revisions, tmp_path):
    writer, reader, _ = revisions
    rules = tmp_path / "custom.json"
    rules.write_text('{"version":1,"fields":["title","vendor_code"]}')
    original = feed(tmp_path, 10, [("501", "Монитор Aster Alpha"), ("502", "Монитор Aster Beta")], "all")
    apply(writer, original, rules=rules)

    def documents():
        return dict((row["offer_id"], row["document_text"]) for row in reader.execute("""
            SELECT o.offer_id, d.document_text FROM catalog_offers o JOIN search_documents d USING (doc_key)
            WHERE o.source_key='softline'
        """))

    custom = documents()
    assert custom["502"] == "Монитор Aster Beta · CAT-RF-502"
    updated = feed(tmp_path, 11, [("501", "Монитор Aster Alpha Pro")], "delta")
    result = apply(writer, updated, mode="upsert")
    assert result["vectors"]["processed"] == 1
    assert documents() == {"501": "Монитор Aster Alpha Pro · CAT-RF-501", "502": custom["502"]}
    assert reader.execute("SELECT vector_fields FROM catalog_sources WHERE source_key='softline'").fetchone() == {
        "vector_fields": ["title", "vendor_code"],
    }

    defaults = tmp_path / "default.json"
    defaults.write_text(json.dumps({"version": 1, "fields": DEFAULT_FIELDS}, ensure_ascii=False))
    before = visible_state(reader)
    assert apply(writer, updated, mode="upsert", rules=defaults, check=True)["status"] == "checked"
    assert visible_state(reader) == before
    dictionary_before = reader.execute("SELECT term, xmin::text FROM catalog_title_terms ORDER BY term").fetchall()
    result = apply(writer, updated, mode="upsert", rules=defaults)
    assert reader.execute("SELECT term, xmin::text FROM catalog_title_terms ORDER BY term").fetchall() == dictionary_before
    assert result["changes"]["updated"] == 0
    assert result["vectors"]["processed"] == 2 and result["reload_required"] is True
    assert "CAT-RF-502" not in documents()["502"]
    assert reader.execute("SELECT vector_fields FROM catalog_sources WHERE source_key='softline'").fetchone() == {
        "vector_fields": DEFAULT_FIELDS,
    }


def test_older_snapshot_cannot_override_latest_dated_update_after_undated_batch(revisions, tmp_path):
    writer, reader, _ = revisions
    newer = feed(tmp_path, "2026-10-15T15:00:00+03:00", [("501", "Монитор Aster Alpha")], "newer")
    apply(writer, newer, mode="upsert")
    undated = feed(tmp_path, None, [("501", "Монитор Aster Alpha Prime")], "undated")
    apply(writer, undated, mode="upsert")
    earlier = feed(tmp_path, "2026-10-15 11:59", [("501", "Монитор Aster Old"), ("502", "Монитор Aster Beta")], "earlier")
    before = visible_state(reader)
    with pytest.raises(ValueError, match="older than"):
        apply(writer, earlier)
    assert visible_state(reader) == before
    assert apply(writer, earlier, source_key="other", check=True)["status"] == "checked"
    assert visible_state(reader) == before
