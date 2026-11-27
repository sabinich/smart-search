import copy
import gzip
import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.audit_offer_descriptions import audit
from searchapp.catalog_quality import CARD, DISK, FLASH, MANUAL, VA, WATTS, reconcile
from searchapp.structured_facets import catalog_values


def offer(title, attrs=None, *, category="Флешки USB", units=None, kind="hardware", **kw):
    return dict(offer_id="42", title=title, vendor=kw.pop("vendor", "Netac"), vendor_code=kw.pop("vendor_code", "P1"),
                category_name=category, kind=kind, attributes=attrs or {}, attribute_units=units or {},
                description=kw.pop("description", ""), **kw)


@pytest.mark.parametrize(("category", "title", "field", "nominal"), [
    ("Жесткие диски", "HDD Acme 2 TB, cache 256 MB", DISK, "2000"),
    ("Внешние HDD", "Внешний HDD Netac 1 ТБ", DISK, "1000"),
    ("Внутренние твердотельные накопители (SSD)", "SSD Acme 1.92 TB", DISK, "1920"),
    ("Внешние SSD", "Внешний SSD Acme 500GB", DISK, "500"),
    ("Флешки USB", "Флешка Netac 32 GB", FLASH, "32"),
    ("Карты памяти", "Карта microSD Netac 64 ГБ", CARD, "64"),
])
def test_sale_unit_nominal_from_exact_title(category, title, field, nominal):
    r = reconcile(offer(title, category=category))
    assert (r.capacity_status, r.nominal_capacity_gb) == ("matched", nominal)
    assert r.attributes[field] == [nominal + " GB"]
    assert any(c["field"] == "nominal_capacity_gb" and c["evidence"][0]["source"] == "title" for c in r.claims)


def test_unitless_reading_is_never_proof_of_market_capacity():
    row = offer("Флешка Netac U185", {FLASH: ["29.8"]})
    original = copy.deepcopy(row)
    r = reconcile(row)
    assert row == original and r.capacity_status == "missing" and r.nominal_capacity_gb is None
    assert FLASH in r.blocked_fields and FLASH not in r.attributes and "32 GB" not in r.summary
    assert any(w["evidence"][0]["value"] == "29.8" for w in r.warnings)


def test_title_proves_nominal_separately_from_hypothesis_and_facet_consumer():
    r = reconcile(offer("Флешка USB 32GB", {FLASH: ["29,8"]}))
    assert r.nominal_capacity_gb == "32"
    assert any(w["status"] == "hypothesis" for w in r.warnings)
    assert catalog_values(r.attributes)["flash_capacity"] == (Decimal(32),)
    c, = [c for c in r.claims if c["field"] == "nominal_capacity_gb"]
    assert c["evidence"] == [{"source": "title", "value": "32GB"}]


@pytest.mark.parametrize(("attrs", "units"), [
    ({FLASH: ["32 GB"]}, {}), ({FLASH: ["32"]}, {FLASH: ["ГБ"]}), ({"Ёмкость (ГБ)": ["32"]}, {}),
])
def test_explicit_unit_inside_value_schema_or_field_name(attrs, units):
    assert reconcile(offer("Флешка Netac", attrs, units=units)).nominal_capacity_gb == "32"


def test_decimal_disagreement_blocks_every_capacity_alias():
    r = reconcile(offer("Флешка Netac 32GB", {"Ёмкость": ["64 GB"], "Объем накопителя": ["64 GB"]}))
    assert (r.capacity_status, r.nominal_capacity_gb) == ("conflicting", None)
    assert set(r.blocked_fields) == {"Ёмкость", "Объем накопителя"}
    assert "flash_capacity" not in catalog_values(r.attributes)
    assert {e["source"] for e in r.warnings[-1]["evidence"]} == {"title", "attributes.Ёмкость", "attributes.Объем накопителя"}


@pytest.mark.parametrize(("title", "attr", "state"), [
    ("Карта Netac", "29.8 GiB", "missing"),
    ("Карта Netac 32 GB", "29.8 GiB", "matched"),
    ("Карта Netac 32 GB", "32 GiB", "conflicting"),
    ("Карта Netac 32 GB 64 GB", "32 GB", "conflicting"),
])
def test_binary_and_decimal_are_distinct(title, attr, state):
    r = reconcile(offer(title, {CARD: [attr]}, category="Карты памяти"))
    assert r.capacity_status == state


@pytest.mark.parametrize(("category", "title"), [
    ("Оперативная память", "ОЗУ 2x16GB DDR5"),
    ("Десктопы", "ПК Acme 32 GB RAM / 1 TB SSD"),
    ("Док-станции для накопителей", "Док-станция для SSD до 4 TB"),
    ("Внешние аккумуляторы", "PowerBank 32 GB"),
    ("Флешки USB", "Комплект из 2 флешек по 16 GB"),
    ("Внутренние твердотельные накопители (SSD)", "SSD Kingston набор скоб для установки SSD 32 GB"),
])
def test_context_is_not_a_standalone_storage_sku(category, title):
    r = reconcile(offer(title, category=category))
    assert r.capacity_status == "not_applicable" and r.nominal_capacity_gb is None


@pytest.mark.parametrize("title", ["Флешка U32", "Флешка 32 Gb/s", "Флешка USB 32 GB/s", "Флешка до 32 GB"])
def test_code_rate_and_limits_are_not_nominal(title):
    assert reconcile(offer(title)).capacity_status == "missing"


def test_labeled_body_is_evidence_generic_mentions_are_not():
    assert reconcile(offer("Флешка", description="Ёмкость накопителя: 32 ГБ")).nominal_capacity_gb == "32"
    assert reconcile(offer("Флешка", description="Есть также модель 32 ГБ")).nominal_capacity_gb is None


def ups(**changes):
    row = offer("ИБП Ippon Back Basic 2200 Euro 2200VA (1108028)", {VA: ["1320"], WATTS: ["2200"]},
                category="ИБП (Источники бесперебойного питания)", units={VA: "В·А", WATTS: "Вт"},
                vendor="Ippon", vendor_code="1108028",
                description="выходная мощность 1320 В·А, эффективная мощность 2200 Вт")
    return {**row, **changes}


def test_pinned_manual_uses_exact_variant_and_keeps_conflicting_evidence():
    row = ups()
    old = copy.deepcopy(row)
    r = reconcile(row)
    assert row == old and r.status == "corrected"
    assert r.attributes[WATTS] == ["1320"] and r.attributes[VA] == ["2200"]
    assert "2200 Вт" not in r.summary and "1320 Вт" in r.summary
    for c in [c for c in r.claims if c["field"] in (VA, WATTS)]:
        assert c["status"] == "verified" and MANUAL in {e["source"] for e in c["evidence"]}
    assert any(e["value"] == "2200" and e["source"] == "attributes." + WATTS for w in r.warnings for e in w["evidence"])


@pytest.mark.parametrize("change", [
    {"vendor": "Другая фирма"}, {"vendor_code": "1108031"}, {"title": "Ippon Back Basic 2200"},
    {"title": "Ippon Back Basic 2200 Euro Rev.2"}, {"title": "Батарея для Ippon Back Basic 2200 Euro"},
    {"category_name": "Аксессуары"}, {"kind": "software"},
])
def test_no_transfer_of_manufacturer_proof_to_similar_variants(change):
    r = reconcile(ups(**change))
    assert not any(e["source"] == MANUAL for c in r.claims for e in c["evidence"])


def test_other_ups_does_not_swap_watts_and_va_by_guess():
    r = reconcile(ups(title="ИБП другой модели", vendor_code="123"))
    assert set(r.blocked_fields) == {WATTS, VA} and r.status == "conflicting"
    assert "watts_exceed_va" in {w["code"] for w in r.warnings}


def test_identity_missing_and_explicit_negative_keep_different_meanings():
    row = offer("Мышь Netac серо-зеленая", {"Производитель": ["Acme"], "Камера": ["Нет"], "Дисплей": ["другое или отсутствует"]},
                category="Мыши")
    r = reconcile(row)
    assert set(r.blocked_fields) == {"Дисплей", "Производитель"} and r.attributes["Камера"] == ["Нет"]
    assert any(c["status"] == "negative" and c["field"] == "Камера" for c in r.claims)
    assert not any(c["field"] == "Дисплей" for c in r.claims)
    assert "P1" in r.summary and "Netac" in r.summary


def test_software_facts_keep_architecture_separate_from_os_and_license_action():
    row = offer("Продление лицензии для Linux", {"Тип лицензии": ["Полная версия"], "Совместимая архитектура/платформа": ["x86-64"]},
                kind="software", category="Редакторы")
    r = reconcile(row)
    assert "Тип лицензии" in r.blocked_fields and r.attributes["Платформа"] == ["linux"]
    assert r.attributes["Совместимая архитектура/платформа"] == ["x86-64"]
    for title in ("Без подписки для Linux", "Для Windows или Linux", "для Linux и Windows"):
        out = reconcile(offer(title, kind="software"))
        assert "Тип лицензии" not in out.attributes and "Платформа" not in out.attributes


def test_audit_publishes_complete_directory_and_leaves_no_partial_output(tmp_path):
    xml = tmp_path / "input.xml"
    xml.write_text('<yml_catalog><shop><categories><category id="1">Флешки USB</category></categories><offers>'
                   '<offer id="a"><name>Флешка</name><categoryId>1</categoryId><vendor>Acme</vendor><vendorCode>A</vendorCode>'
                   '<param name="Тип продукта">электроника</param><param name="Ёмкость" unit="ГБ">32</param></offer>'
                   '</offers></shop></yml_catalog>')
    out = tmp_path / "audit"
    with pytest.raises(ValueError, match="expected 2"):
        audit(xml, out, expected=2)
    assert list(tmp_path.iterdir()) == [xml]
    stats = audit(xml, out, expected=1)
    assert stats["capacity"]["matched"] == 1 and stats["body"]["composed_when_missing"] == 1
    with gzip.open(out / "offers.jsonl.gz", "rt", encoding="utf-8") as f:
        row = json.loads(f.readline())
        assert row["nominal_capacity_gb"] == "32" and row["offer_id"] == "a"
    with pytest.raises(FileExistsError):
        audit(xml, out, expected=1)



def test_pcie_lane_width_is_not_a_pack_size_and_kit_title_cannot_reintroduce_capacity():
    assert reconcile(offer("SSD Acme PCIe 4.0 x4 1 TB", category="Внешние SSD")).nominal_capacity_gb == "1000"
    r = reconcile(offer("Набор 2x16 GB", {FLASH: ["32 GB"]}))
    assert r.nominal_capacity_gb is None and not r.attributes and "16 GB" not in r.search_title


def test_projection_feeds_both_search_indexes_and_preserves_display_rows():
    from searchapp.inventory_selection import InventorySelection
    from searchapp.offer_evidence_index import EvidenceIndex

    rows = [{**offer(title, {FLASH: [cap]}), "offer_id": oid, "category_id": "flash"} for oid, title, cap in [
        ("matched", "Флешка Netac 32 GB", "29.8"), ("missing", "Флешка Netac U1", "29.8"),
        ("conflicting", "Флешка Netac 32 GB", "64 GB")]]
    rows.append({**ups(), "category_id": "ups"})
    original = copy.deepcopy(rows)
    indexed = [reconcile(row).search_row(row) for row in rows]
    assert rows == original
    selector = InventorySelection(indexed)
    evidence = EvidenceIndex(indexed, selector)
    numeric = {item.oid: item.numbers for item in selector.items["flash"]}
    amounts = {item.id: item.amounts for item in evidence.by_vendor["netac"]}
    assert numeric["matched"]["емкость"] == (Decimal(32),) and amounts["matched"]["gb"] == {32}
    for oid in ("missing", "conflicting"):
        assert not numeric[oid].get("емкость") and not amounts[oid].get("gb")
    powers = selector.items["ups"][0].numbers
    assert powers["выходная мощность"] == (Decimal(2200),) and powers["эффективная мощность"] == (Decimal(1320),)
    assert evidence.by_vendor["ippon"][0].amounts["va"] == {2200}
    assert evidence.by_vendor["ippon"][0].amounts["w"] == {1320}


def test_body_with_hidden_html_does_not_create_facts_and_wrong_unit_is_not_gb():
    r = reconcile(offer("Флешка", {FLASH: ["32 Gb"]}, description="<script>Ёмкость: 128 GB</script>"))
    assert r.nominal_capacity_gb is None


def test_software_specificity_and_exact_identity_for_official_evidence():
    r = reconcile(offer("Только для Windows", {"Платформа": ["Linux"]}, kind="software", category="Редакторы"))
    assert "Платформа" in r.blocked_fields
    row = ups()
    row["attributes"]["Код производителя"] = ["другой"]
    assert not any(e["source"] == MANUAL for c in reconcile(row).claims for e in c["evidence"])


def test_conflicting_hdd_and_ssd_labels_still_share_physical_disk_capacity_only():
    r = reconcile(offer("Внешний SSD Netac 1 TB", {DISK: ["1000 GB"]}, category="Внешние HDD"))
    assert r.storage_class == "disk_unspecified" and r.nominal_capacity_gb == "1000"
    assert any(w["code"] == "disk_subtype_disagreement" for w in r.warnings)


def test_published_projection_joins_only_same_snapshot_and_variant(tmp_path):
    from searchapp.catalog_quality import project_search_rows

    xml = tmp_path / "feed.xml"
    xml.write_text('<yml_catalog><shop><categories><category id="1">Флешки USB</category></categories><offers>'
                   '<offer id="42"><name>Флешка Netac</name><vendor>Netac</vendor><vendorCode>P1</vendorCode>'
                   '<categoryId>1</categoryId><param name="Тип продукта">электроника</param>'
                   '<param name="Ёмкость" unit="ГБ">32</param></offer></offers></shop></yml_catalog>')
    directory = tmp_path / "audit"
    sha = audit(xml, directory, expected=1)["xml_sha256"]
    raw = offer("Флешка Netac", {FLASH: ["32"]})
    assert reconcile(raw).nominal_capacity_gb is None
    row, = project_search_rows([raw], directory, xml_sha256=sha)
    assert row["nominal_capacity_gb"] == "32" and row["attributes"][FLASH] == ["32 GB"]
    assert raw["attributes"] == {FLASH: ["32"]}
    with pytest.raises(ValueError, match="snapshot"):
        project_search_rows([raw], directory, xml_sha256="old")
    with pytest.raises(ValueError, match="variant identity"):
        project_search_rows([{**raw, "vendor_code": "P2"}], directory, xml_sha256=sha)


def test_zero_size_and_contradictory_binary_sizes_never_supply_a_nominal():
    assert reconcile(offer("Флешка 0 GB")).capacity_status == "missing"
    result = reconcile(offer("Карта памяти", {CARD: ["16 GiB", "32 GiB"]}, category="Карты памяти"))
    assert result.capacity_status == "conflicting" and result.nominal_capacity_gb is None
    assert CARD in result.blocked_fields


def test_accessory_does_not_keep_capacity_parameter_with_unit_in_name():
    result = reconcile(offer("Док-станция для SSD 1 TB", {"Ёмкость диска (ГБ)": ["1000"]}, category="Внешние SSD"))
    assert result.nominal_capacity_gb is None and "Ёмкость диска (ГБ)" in result.blocked_fields


def test_audit_reads_nested_xml_description_the_same_way_as_importer(tmp_path):
    from searchapp.feed import read_feed

    source = tmp_path / "feed.xml"
    source.write_text(
        '<yml_catalog><shop><categories><category id="1">Флешки USB</category></categories><offers>'
        '<offer id="42" available="true"><name>Флешка Acme</name><categoryId>1</categoryId>'
        '<url>https://store.softline.ru/item</url><vendor>Acme</vendor>'
        '<param name="Тип продукта">Электроника</param>'
        '<description><p>Ёмкость: 32 GB</p></description></offer></offers></shop></yml_catalog>'
    )
    directory = tmp_path / "audit"
    stats = audit(source, directory, expected=1)
    assert stats["body"] == {"present": 1}
    imported = next(read_feed(source).offers)
    with gzip.open(directory / "offers.jsonl.gz", "rt", encoding="utf-8") as records:
        record = json.loads(next(records))
    assert record["nominal_capacity_gb"] == imported.quality_details["nominal_capacity_gb"] == "32"
    assert record["attributes"] == imported.attributes
