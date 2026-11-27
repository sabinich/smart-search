import gzip

from scripts import audit_catalog


XML = """<yml_catalog date="2026-11-25 14:12"><shop><categories>
<category id="1">Store</category><category id="2" parentId="1">Software</category>
</categories><offers>
<offer id="001" available="false" group_id="007"><group_id>007</group_id>
<name>License  A</name><categoryId>2</categoryId><vendor> ACME </vendor>
<vendorCode>AA-1</vendorCode><currencyId>RUR</currencyId><price>0</price>
<url>https://store.softline.ru/a</url><picture>https://img.softline.com/a.jpg</picture>
<param name="Тип продукта">Софт</param><param name="Версия">—</param></offer>
<offer id="002" available="true"><group_id>007</group_id><name>License B</name>
<categoryId>2</categoryId><price>19.95</price><review>Example</review></offer>
</offers></shop></yml_catalog>""".encode()


def test_raw_catalog_distinguishes_group_sources_and_price_normalization(tmp_path):
    path = tmp_path / "feed.xml"
    path.write_bytes(XML)
    raw = audit_catalog.read_xml(path)

    assert raw.offers["001"]["family_id"] == "007"
    assert raw.offers["001"]["price"] is None
    assert raw.offers["001"]["kind"] == "software"
    assert raw.offers["001"]["currency"] == "RUB"
    assert raw.offers["001"]["vendor"] == "ACME"
    assert raw.offers["002"]["doc_key"] == "family:007"
    assert raw.counts["group_sources"] == {"both_equal": 1, "tag_only": 1}
    assert raw.counts["commerce_markers"] == {"tag:review": 1}
    assert raw.categories["2"]["path"] == ["Store", "Software"]


def test_raw_picture_and_product_origins_are_counted_independently(tmp_path):
    path = tmp_path / "feed.xml"
    path.write_bytes(XML)
    raw = audit_catalog.read_xml(path)

    assert raw.counts["product_url_origins"] == {"https://store.softline.ru": 1, "(missing)": 1}
    assert raw.counts["picture_url_origins"] == {"https://img.softline.com": 1, "(missing)": 1}


def test_lineage_hash_is_for_input_bytes_and_must_match_latest_snapshot(tmp_path):
    path = tmp_path / "feed.xml"
    path.write_bytes(XML)
    compressed = tmp_path / "feed.xml.gz"
    compressed.write_bytes(gzip.compress(XML, mtime=0))
    plain = audit_catalog.read_xml(path)
    raw = audit_catalog.read_xml(compressed)
    assert raw.offers == plain.offers
    assert raw.sha256 != plain.sha256

    old = {"sha256": raw.sha256, "source_date": raw.date, "offer_count": 2, "category_count": 2}
    latest = {**old, "sha256": plain.sha256}
    assert audit_catalog.lineage(raw, latest, old)["current_snapshot_matches"] is False
    assert audit_catalog.lineage(raw, old, old)["current_snapshot_matches"] is True


def test_comparison_reports_wrong_fields_and_both_directions_of_missing_ids():
    expected = {"001": {"available": False, "family_id": "007"}, "002": {"available": True}}
    actual = [("001", {"available": True, "family_id": "007"}), ("003", {"available": False})]

    report = audit_catalog.compare_rows(expected, actual)

    assert report["raw_only"] == {"count": 1, "sample": ["002"]}
    assert report["db_only"] == {"count": 1, "sample": ["003"]}
    assert report["field_mismatches"]["available"] == {"count": 1, "sample": ["001"]}
    assert "family_id" not in report["field_mismatches"]
