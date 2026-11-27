import io
import os
from contextlib import nullcontext
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from lxml import etree
from psycopg import sql
from psycopg.rows import dict_row

from scripts.audit_catalog import compare_offers, read_xml
from searchapp import database
from searchapp.api import create_app
from searchapp.catalog_quality import FLASH, MANUAL, VA, WATTS
from searchapp.feed import read_feed


def catalog(title, params=(), body="", category="Флешки USB", kind="Электроника", vendor="Acme", code="A-1"):
    root = etree.Element("yml_catalog")
    shop = etree.SubElement(root, "shop")
    categories = etree.SubElement(shop, "categories")
    etree.SubElement(categories, "category", id="1").text = category
    offers = etree.SubElement(shop, "offers")
    offer = etree.SubElement(offers, "offer", id="sku", available="true")
    for key, value in (("name", title), ("categoryId", "1"), ("vendor", vendor), ("vendorCode", code),
                       ("price", "99"), ("url", "https://store.softline.ru/test/"), ("description", body)):
        etree.SubElement(offer, key).text = value
    for key, value, unit in [("Тип продукта", kind, None), *params]:
        param = etree.SubElement(offer, "param", name=key)
        param.text = value
        if unit is not None:
            param.set("unit", unit)
    return etree.tostring(root, encoding="utf-8")


def parse(*args, **kwargs):
    return next(read_feed(io.BytesIO(catalog(*args, **kwargs))).offers)


def test_conflicting_units_same_value_and_unknown_are_auditable():
    offer = parse("USB Acme", [(FLASH, "1", None), (FLASH, "1", "ГБ"), (FLASH, "1", "ТБ"),
                              ("Камера", "Нет", None), ("Экран", "н/д", None)])
    assert offer.raw_attributes[FLASH] == ["1", "1", "1"]
    assert offer.attribute_units == {FLASH: [None, "ГБ", "ТБ"]}
    assert offer.raw_attributes["Экран"] == ["н/д"]
    assert offer.attributes["Камера"] == ["Нет"]
    assert FLASH not in offer.attributes and "Экран" not in offer.attributes
    assert offer.quality_status == "conflicting"
    assert offer.quality_details["capacity_status"] == "conflicting"
    assert FLASH in offer.quality_details["blocked_fields"]
    assert {e.get("unit") for w in offer.quality_details["warnings"] if w["code"] == "capacity_conflict"
            for e in w["evidence"]} == {None, "ГБ", "ТБ"}


def test_source_displays_as_before_and_reconciler_only_sees_product_body():
    raw = ("<h2>Как купить</h2><p>Ёмкость: 8 ГБ. " + "Корзина " * 700
           + "</p><h2>Характеристики</h2><p>Ёмкость: 32 ГБ</p><p>Минимальная покупка: от 1 до 24 шт.</p>")
    offer = parse("USB Acme", body=raw)
    assert len(offer.description) == 4000 and "Корзина" in offer.description
    assert "32 ГБ" in offer.index_description and "Корзина" not in offer.index_description
    assert offer.purchase_terms["quantity_tiers"] == [{"min": 1, "max": 24, "unit": "шт."}]
    assert offer.attributes[FLASH] == ["32 GB"] and offer.quality_details["capacity_status"] == "matched"


def test_description_may_contain_actual_xml_children_and_tail_text():
    xml = etree.fromstring(catalog("Редактор", category="Редакторы", kind="Софт"))
    description = xml.find(".//description")
    etree.SubElement(description, "h2").text = "Как купить"
    etree.SubElement(description, "p").text = "Добавьте в корзину"
    etree.SubElement(description, "h2").text = "Совместимость"
    etree.SubElement(description, "b").text = "Версия"
    description[-1].tail = " для Linux"
    offer = next(read_feed(io.BytesIO(etree.tostring(xml))).offers)
    assert offer.index_description == "Версия для Linux"
    assert "корзину" in offer.description and "как купить" in offer.purchase_terms["excluded_sections"]


def test_platform_and_license_conflicts_do_not_return_via_title_fallback():
    offer = parse("Продление лицензии только для Linux", [
        ("Платформа", "Windows", None), ("Тип лицензии", "Полная версия", None),
        ("Совместимая архитектура/платформа", "ARM64", None), ("Срок действия", "12 мес.", None),
    ], category="Редакторы", kind="Софт")
    assert offer.platform == "arm64" and offer.duration == "12 мес."
    assert offer.license_type is None
    assert {"Платформа", "Тип лицензии"} <= set(offer.quality_details["blocked_fields"])


@pytest.mark.parametrize("body", ["", "Минимальная покупка: от 1 до 24 шт."])
def test_composed_description_includes_variant_identity_and_declared_facts(body):
    offer = parse("Редактор", [("Формат файла", "SVG", None), ("Примечание", "я" * 5000, None)],
                  body=body, category="Редакторы", kind="Софт")
    for fragment in ("Редактор", "Acme", "A-1", "Формат файла — SVG"):
        assert fragment in offer.index_description
    assert len(offer.index_description) <= 4000
    assert "покупка" not in offer.index_description and "24" not in offer.index_description
    if body:
        assert offer.purchase_terms["quantity_tiers"][0]["max"] == 24


def test_valid_attrs_are_their_own_raw_record_with_sparse_quality_metadata():
    offer = parse("Клавиатура", [("Цвет", "Синий", None), ("Подключение", "USB", None)], category="Клавиатуры")
    assert offer.raw_attributes is None and offer.attribute_units == {}
    assert offer.quality_status == "declared" and not offer.quality_details.get("claims")


@pytest.fixture
def conn():
    dsn = os.getenv("PROJECTION_TEST_DSN")
    if not dsn:
        pytest.skip("set PROJECTION_TEST_DSN to a disposable PostgreSQL database")
    schema = sql.Identifier("projection_test_" + uuid4().hex)
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            connection.execute(sql.SQL("SET search_path TO {}, public").format(schema))
            yield connection
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_migration_import_reimport_and_audit(conn, tmp_path, monkeypatch):
    migrations = database.MIGRATIONS
    prior = tmp_path / "prior"
    prior.mkdir()
    for path in migrations.glob("*.sql"):
        if path.name[:3] < "019":
            (prior / path.name).symlink_to(path)
    with monkeypatch.context() as patch:
        patch.setattr(database, "MIGRATIONS", prior)
        database.migrate(conn)
    conn.execute("INSERT INTO catalog_categories VALUES ('1',NULL,'Old','1',ARRAY['Old'])")
    conn.execute("""INSERT INTO catalog_offers(offer_id,doc_key,title,title_norm,vendor,category_id,kind,
                 available,currency,url,description,attributes) VALUES
                 ('sku','offer:sku','Old','old','Acme','1','hardware',true,'RUB','legacy','old checkout','{}')""")
    database.migrate(conn)
    database.migrate(conn)
    assert conn.execute("SELECT quality_status,index_description FROM catalog_offers").fetchone() == {
        "quality_status": None, "index_description": "",
    }

    path = tmp_path / "feed.xml"
    def publish(data):
        path.write_bytes(data)
        result = database.import_catalog(conn, path)
        assert result["offers"] == 1 and path.read_bytes() == data
        with conn.transaction():
            diff = compare_offers(conn, read_xml(path))
            assert diff["matched_ids"] == 1 and not diff["field_mismatches"]
        return conn.execute("""SELECT o.*,d.document_text,d.text_hash,
                            coalesce(o.raw_attributes,o.attributes) AS original
                            FROM catalog_offers o JOIN search_documents d USING (doc_key)""").fetchone()

    ups = catalog("ИБП Ippon Back Basic 2200 Euro 2200VA (1108028)",
                  [(VA, "1320", "В·А"), (WATTS, "2200", "Вт")],
                  "<p>Защита питания. Эффективная мощность: 2200 Вт.</p><p>Минимальная покупка: от 2 до 9 шт.</p>"
                  "<h2>Как купить</h2><p>Заполните корзину.</p>", "ИБП", vendor="Ippon", code="1108028")
    first = publish(ups)
    assert first["original"][WATTS] == ["2200"] and first["attributes"][WATTS] == ["1320"]
    assert first["quality_status"] == "corrected" and first["price"] == 99
    assert any(e["source"] == MANUAL for c in first["quality_details"]["claims"]
               if c["status"] == "verified" for e in c["evidence"])
    assert "1320 Вт" in first["document_text"] and "корзину" not in first["document_text"]
    assert "2200 Вт" not in first["index_description"] and "2200 Вт" in first["description"]
    assert "покупка" not in first["document_text"] and "покупка" in first["description"]
    assert first["purchase_terms"]["quantity_tiers"][0]["max"] == 9
    assert publish(ups)["text_hash"] == first["text_hash"]
    new_tier = ups.replace(b" 9 ", b" 90 ")
    changed = publish(new_tier)
    assert changed["purchase_terms"]["quantity_tiers"][0]["max"] == 90
    assert changed["text_hash"] == first["text_hash"]

    latest = publish(catalog("Редактор", [("Платформа", "Windows", None)], category="Редакторы", kind="Софт"))
    assert latest["text_hash"] != first["text_hash"] and "1320 Вт" not in latest["document_text"]
    assert "Платформа — Windows" in latest["index_description"]
    assert latest["index_description"] in latest["document_text"] and latest["purchase_terms"] == {}
    assert latest["attribute_units"] == {} and latest["raw_attributes"] is None
    assert latest["quality_status"] == "declared" and not latest["quality_details"].get("claims")
    assert latest["platform"] == "windows" and latest["original"] == latest["attributes"]
    terms_only = publish(catalog("Редактор", [("Платформа", "Windows", None)],
                                 body="Минимальная покупка: от 25 до 50 шт.", category="Редакторы", kind="Софт"))
    assert terms_only["index_description"] == latest["index_description"]
    assert terms_only["text_hash"] == latest["text_hash"]
    assert terms_only["purchase_terms"]["quantity_tiers"][0]["min"] == 25


def test_http_offer_facts_follow_exact_sku_and_import_source(conn, tmp_path):
    database.migrate(conn)
    app = create_app(SimpleNamespace(assistant_url=None, allowed_origins=()))
    app.state.pool = SimpleNamespace(connection=lambda: nullcontext(conn))
    client = TestClient(app)
    path = tmp_path / "feed.xml"
    url = "/api/v1/offers/sku/facts"

    def published_facts(data):
        path.write_bytes(data)
        receipt = database.import_catalog(conn, path)
        conn.execute("SET default_transaction_read_only TO on")
        try:
            response = client.get(url)
        finally:
            conn.execute("RESET default_transaction_read_only")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        facts = response.json()
        assert facts["offer_id"] == "sku" and facts["source"]["snapshot_sha256"] == receipt["sha256"]
        assert facts["source"]["url"] == "https://store.softline.ru/test/"
        return facts

    ups = published_facts(catalog("ИБП Ippon Back Basic 2200 Euro 2200VA (1108028)",
                                  [(VA, "1320", "В·А"), (WATTS, "2200", "Вт")],
                                  "Минимальная покупка: от 1 до 24 шт.", "ИБП", vendor="Ippon", code="1108028"))
    assert ups["category_name"] == "ИБП" and ups["vendor_code"] == "1108028"
    assert ups["quality_status"] == "corrected" and ups["capacity_status"] == "not_applicable"
    assert ups["source"]["raw_attributes"][WATTS] == ["2200"] and ups["attributes"][WATTS] == ["1320"]
    assert ups["source"]["attribute_units"][WATTS] == ["Вт"] and "покупка" in ups["source"]["description"]
    assert any(c["status"] == "verified" and c["field"] == WATTS and c["value"] == "1320 Вт"
               and MANUAL in {e["source"] for e in c["evidence"]} for c in ups["claims"])
    assert any(w["code"] == "official_override" for w in ups["warnings"])
    assert ups["purchase_terms"]["quantity_tiers"] == [{"min": 1, "max": 24, "unit": "шт."}]
    assert ups["price"] == 99 and ups["currency"] == "RUB" and ups["nominal_capacity_gb"] is None

    nominal = published_facts(catalog("USB Acme", [(FLASH, "32 GB", None)]))
    assert nominal["source"]["raw_attributes"] == nominal["attributes"]
    assert nominal["source"]["snapshot_sha256"] != ups["source"]["snapshot_sha256"]
    assert nominal["nominal_capacity_gb"] == "32" and nominal["capacity_status"] == "matched"
    assert nominal["storage_class"] == "usb_flash" and not nominal["warnings"] and not nominal["purchase_terms"]

    conflict = published_facts(catalog("USB Acme", [(FLASH, "1", "ГБ"), (FLASH, "1", "ТБ")]))
    assert conflict["capacity_status"] == "conflicting" and conflict["nominal_capacity_gb"] is None
    assert FLASH in conflict["blocked_fields"] and FLASH not in conflict["attributes"]
    assert conflict["source"]["raw_attributes"][FLASH] == ["1", "1"]
    assert conflict["source"]["attribute_units"][FLASH] == ["ГБ", "ТБ"]
    assert client.get("/api/v1/offers/A-1/facts").status_code == 404
    assert client.post(url).status_code == 405
    conn.execute("UPDATE catalog_offers SET quality_status=NULL WHERE offer_id='sku'")
    assert client.get(url).status_code == 503


def test_named_section_requires_offer_evidence_and_respects_budget(conn):
    from searchapp.category_overview import CategoryOverview
    from searchapp.normalize import interpret
    from searchapp.search import search_parameters

    database.migrate(conn)
    conn.execute("INSERT INTO catalog_categories VALUES ('t',NULL,'Термометры','t',ARRAY['Термометры'])")
    with conn.cursor() as cursor:
        cursor.executemany("""
            INSERT INTO catalog_offers(offer_id, doc_key, title, title_norm, category_id, vendor, kind,
                   available, currency, price, url, description, index_description, attributes)
            VALUES (%(id)s,%(id)s,%(title)s,lower(%(title)s),'t','Acme','hardware',
                    true,'RUB',%(price)s,'https://example.org/item','',%(body)s,'{}')
        """, [dict(id=str(i), title=title, price=price, body=body)
              for i, (title, price, body) in enumerate([
                  ("Термометр A", 300, ""), ("Acme B", 350, "Цифровой термометр"),
                  ("Чехол для термометра", 50, "Цифровой термометр"),
                  ("Acme C", 900, "Цифровой термометр"), ("Acme D", 100, "Запасная батарея"),
              ])])
    query = "Термометры"
    topic = CategoryOverview([dict(category_id="t", name=query, kind="hardware")], {}).match(query)
    params = search_parameters(conn, interpret(query), {"kind": "hardware", "max_price": 400})
    assert {row["offer_id"] for row in topic.rows(conn, topic.parameters(params))} == {"0", "1"}
