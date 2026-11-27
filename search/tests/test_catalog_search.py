import io
import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from searchapp.database import import_catalog, migrate
from searchapp.feed import CatalogError, read_feed
from searchapp.hardware_topics import HARDWARE_TOPICS
from searchapp.normalize import interpret, text_key
from searchapp.search import Semantic, _direct_names, merge_ranks, search
from searchapp.topics import topics_for


def test_stream_keeps_offer_identity_and_strips_unknown_facts():
    sample = io.BytesIO(b"""<?xml version="1.0" encoding="UTF-8"?>
<yml_catalog date="2026-11-25 14:12"><shop><categories>
<category id="root">Equipment</category><category id="leaf" parentId="root">Servers</category>
</categories><offers><offer id="001" available="false" group_id="007"><name> Server  1 </name>
<vendor>X</vendor><vendorCode>S-1</vendorCode><url>https://store.softline.ru/x/s-1/</url>
<picture>https://img.softline.com/example.jpg</picture>
<price>0</price><currencyId>RUR</currencyId><categoryId>leaf</categoryId>
<description>&lt;p&gt;Long&lt;/p&gt;&lt;script&gt;remove me&lt;/script&gt;</description>
<param name="Type">one</param><param name="Type">two</param>
</offer></offers></shop></yml_catalog>""")
    feed = read_feed(sample)
    assert feed.timestamp == "2026-11-25 14:12"
    assert feed.categories["leaf"].path == ("Equipment", "Servers")
    offer = next(feed.offers)
    assert offer.offer_id == "001" and offer.doc_key == "family:007"
    assert offer.price is None and offer.available is False
    assert offer.image_url == "https://img.softline.com/example.jpg"
    assert offer.description == "Long"
    assert offer.attributes["Type"] == ["one", "two"]


def test_product_links_keep_the_store_origin_after_enabling_images():
    sample = io.BytesIO(b"""<yml_catalog><shop><categories><category id='1'>Leaf</category></categories>
<offers><offer id='1' available='true'><name>Title</name><url>https://img.softline.com/file</url>
<categoryId>1</categoryId></offer></offers></shop></yml_catalog>""")
    with pytest.raises(CatalogError, match="URL"):
        next(read_feed(sample).offers)


def test_bad_category_cannot_enter_catalog():
    sample = io.BytesIO(b"<yml_catalog><shop><categories><category id='1' parentId='2'>Leaf</category></categories><offers/></shop></yml_catalog>")
    try:
        read_feed(sample)
    except CatalogError as error:
        assert "parent" in str(error)
    else:
        raise AssertionError("missing parent accepted")


def test_hardware_and_software_are_different_intents():
    assert interpret("сервер").kind == "hardware"
    assert interpret("ПО для сервера").kind == "software"
    assert interpret("Windows Server").kind == "software"
    assert interpret("Серверные опции").kind == "hardware"
    assert interpret("антивирус для Linux на 12 месяцев").filters["platform"] == "linux"
    assert interpret("антивирус для Linux на 12 месяцев").filters["duration"] == "12 мес."
    assert "platform" not in interpret("Astra Linux").filters
    assert interpret("МТС").navigation
    assert text_key("ТЁСТ  1C") == "тест 1c"


def test_rank_fusion_deduplicates_and_retains_membership():
    result = merge_ranks(["a", "b", "b"], ["b", "c"])
    assert [row[0] for row in result] == ["b", "a", "c"]
    assert result[0][2] == {"lexical": 2, "dense": 1}


def test_hardware_cards_do_not_fill_depth_with_a_repeated_maker_code_or_url():
    from searchapp.search import _cards

    def row(offer, title, code, page):
        return {"kind": "hardware", "offer_id": offer, "doc_key": offer, "title_norm": title,
                "model_identity": code, "vendor": "Vendor", "url": page}

    cards = _cards([
        row("1", "descriptive title", "AB-001", "/a"),
        row("2", "reworded description", "AB-001", "/b"),
        row("3", "other seller title", "AB-001-EU", "/b"),
        row("4", "different model", "AB-002", "/c"),
    ], 4, "eligible")
    assert [offer["offer_id"] for offer in cards] == ["1", "4"]
    assert all("model_identity" not in offer for offer in cards)


def test_optional_recommendation_error_leaves_the_search_transaction_usable(monkeypatch):
    import searchapp.search as engine

    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")

    def fail_lookup(conn, *_args, **_kwargs):
        conn.execute("SELECT 1 / 0")

    monkeypatch.setattr(engine, "recommend", fail_lookup)
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        assert engine._supplemental_offers(conn, [{"offer_id": "fixture"}], None) == []
        assert conn.execute("SELECT 1 AS still_ready").fetchone()["still_ready"] == 1


def test_successful_catalog_addition_survives_failure_of_a_different_source(monkeypatch):
    import searchapp.search as engine

    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")

    def fail(conn, *_args, **_kwargs):
        conn.execute("SELECT 1 / 0")

    card = {"source_offer_id": "base", "offer_id": "addon", "evidence_detail": {"rule": "printer_model"}}
    monkeypatch.setattr(engine, "catalog_addons", lambda *_a, **_kw: [card])
    monkeypatch.setattr(engine, "recommend", fail)
    monkeypatch.setattr(engine, "recommend_bought_together", fail)
    with psycopg.connect(dsn, row_factory=dict_row) as conn, conn.transaction():
        assert engine._supplemental_offers(conn, [{"offer_id": "base"}], None) == [
            {**card, "programmatically_verified": True},
        ]


def test_connector_proof_is_insufficient_for_a_requested_video_mode(monkeypatch):
    from contextlib import nullcontext
    import searchapp.search as engine

    class Connection:
        transaction = staticmethod(nullcontext)

    cable = {"source_offer_id": "display", "offer_id": "cable",
             "evidence_detail": {"rule": "native_hdmi_cable"}}
    monkeypatch.setattr(engine, "catalog_addons", lambda *_a, **_kw: [cable])
    monkeypatch.setattr(engine, "recommend", lambda *_a, **_kw: [])
    monkeypatch.setattr(engine, "recommend_bought_together", lambda *_a, **_kw: [])
    conn = Connection()
    assert engine._supplemental_offers(conn, [{}], None, query="монитор 4K 144 Гц") == []
    assert engine._supplemental_offers(conn, [{}], None, query="монитор для компьютера")


def test_named_product_excludes_mentions_from_primary():
    direct = {"title_norm": "vendor named product professional", "vendor": "Vendor"}
    referred = {"title_norm": "other product compatible with named product", "vendor": "Other"}
    assert _direct_names([referred, direct], "named product") == [direct]
    assert _direct_names([referred], "named product") == [referred]


def test_semantic_runtime_failure_leaves_lexical_path_available():
    class FailedEncoder:
        def encode(self, *_args, **_kwargs):
            raise RuntimeError("inference failed")

    semantic = Semantic(FailedEncoder())
    try:
        assert semantic.encode("Astra Linux", timeout=1) is None
    finally:
        semantic.close()


def test_exact_catalog_label_retries_with_quote_inventory_then_prefers_stock(tmp_path):
    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")
    schema = sql.Identifier("customer_catalog_test_" + uuid4().hex)
    feed = tmp_path / "catalog.xml"
    template = """
    <yml_catalog><shop><categories><category id="1">Учебные стенды</category></categories>
    <offers>{offers}</offers></shop></yml_catalog>
    """

    def offer(offer_id, state, price):
        return f"""<offer id="{offer_id}" available="{state}" group_id="{offer_id}">
        <name>УчПроект {offer_id}</name><vendor>Тестовый вендор</vendor><categoryId>1</categoryId>
        <url>https://store.softline.ru/test/demo-{offer_id}/</url><price>{price}</price><currencyId>RUR</currencyId>
        <param name="Тип продукта">Софт</param></offer>"""

    settings = SimpleNamespace(query_budget_ms=450, semantic_floor=0.78)
    quotes = "".join(offer(number, "false", 0) for number in range(1, 5))
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            conn.execute(sql.SQL("SET search_path TO {}, public").format(schema))
            migrate(conn)
            feed.write_text(template.format(offers=quotes))
            import_catalog(conn, feed)
            with conn.transaction():
                result = search(conn, "Учебные стенды", {}, 4, "adaptive", None, settings)
                assert result["inventory"] == "quote"
                assert {slot["offer_id"] for slot in result["top_four"]} == {"1", "2", "3", "4"}
                assert all(not row["availability"] and row["price"] is None for row in result["primary"])
                assert not search(conn, "Учебные стенды", {"max_price": 1000}, 4, "adaptive", None, settings)["primary"]
            feed.write_text(template.format(offers=quotes + offer(5, "true", 900)))
            import_catalog(conn, feed)
            with conn.transaction():
                result = search(conn, "Учебные стенды", {}, 4, "adaptive", None, settings)
                assert result["inventory"] == "priced"
                assert [slot["offer_id"] for slot in result["top_four"]] == ["5"]
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_reclassification_keeps_offer_and_document_in_sync(tmp_path):
    dsn = os.getenv("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("set GRAPH_TEST_DSN for PostgreSQL tests")
    name = sql.Identifier("catalog_test_" + uuid4().hex)
    feed = tmp_path / "catalog.xml"
    template = """<yml_catalog><shop><categories><category id="1">Catalog</category></categories>
    <offers><offer id="1" available="true"><name>Test Card</name><description>Product description</description>
    <url>https://store.softline.ru/test/card/</url><categoryId>1</categoryId>
    <param name="Тип продукта">{kind}</param></offer></offers></shop></yml_catalog>"""

    with psycopg.connect(dsn, row_factory=dict_row, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(name))
        try:
            conn.execute(sql.SQL("SET search_path TO {}, public").format(name))
            migrate(conn)
            feed.write_text(template.format(kind="софт"), encoding="utf-8")
            import_catalog(conn, feed)
            previous = conn.execute("SELECT kind,text_hash FROM search_documents").fetchone()
            assert previous["kind"] == "software"

            feed.write_text(template.format(kind="электроника"), encoding="utf-8")
            import_catalog(conn, feed)
            current = conn.execute("SELECT kind,text_hash FROM search_documents").fetchone()
            assert current == {"kind": "hardware", "text_hash": previous["text_hash"]}
        finally:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(name))
def test_backup_for_an_owned_workstation_is_a_software_request():
    assert interpret("Ищем аварийный бэкап для рабочих станций").kind == "software"
    assert interpret("Нужна система резервного копирования для ноутбуков").kind == "software"
    assert interpret("Ищем сервер для бэкапа рабочих станций").kind == "hardware"


def test_trade_names_map_to_documented_products_and_cues_require_context():
    def labels(value):
        return {topic.label for topic in topics_for(value, HARDWARE_TOPICS)[0]}

    assert "источники бесперебойного питания" in labels("ищем упс чтобы нормально остановить ПК")
    assert "источники бесперебойного питания" not in labels("упс, я ошибся")
    assert "IP-телефония" in labels("хотим настроить сип-телефонию")
