import gzip

from lxml import etree
import pytest

from scripts import catalog_demo_subset
from searchapp.feed import read_feed


def make_feed(path, unknown=False):
    root = etree.Element("yml_catalog", date="2026-11-25 14:12")
    shop = etree.SubElement(root, "shop")
    etree.SubElement(shop, "name").text = "Softline"
    categories = etree.SubElement(shop, "categories")
    etree.SubElement(categories, "category", id="1").text = "Каталог"
    for cid in ("2", "3", "4"):
        etree.SubElement(categories, "category", id=cid, parentId="1").text = "Раздел " + cid
    offers = etree.SubElement(shop, "offers")
    for index, cid in enumerate(["1", "2", "2", "2", "3", "3", "5" if unknown else "3", "1", "1"], 1):
        available = "true" if index in {3, 4, 8, 9} else "false"
        offer = etree.SubElement(offers, "offer", id=str(index), available=available, group_id="8")
        for tag, value in {
            "name": f"Товар {index}", "categoryId": cid, "price": "0" if index == 8 else "1.25", "currencyId": "RUR",
            "url": f"https://store.softline.ru/test/{index}", "picture": "https://img.softline.com/sku.png",
            "description": "[Оригинал] <b>Данные</b>",
        }.items():
            etree.SubElement(offer, tag).text = value
        etree.SubElement(offer, "param", name="Тип продукта").text = "Софт"
    data = etree.tostring(root, encoding="utf-8")
    path.write_bytes(gzip.compress(data))
    return root


def test_caps_each_populated_category_and_copies_original_offer(tmp_path):
    source, demo = (tmp_path / name for name in ("input.xml.gz", "demo.xml"))
    original = make_feed(source)
    before = source.read_bytes()
    result = catalog_demo_subset.export(source, demo, limit=2, pinned_offer_ids=("2", "8"))
    assert result == {"offers": 6, "categories": 4, "populated_categories": 3, "populated_leaves": 2,
                      "populated_parents": 1, "input_offers": 9, "max_offers_per_category": 2,
                      "available_priced_offers": 2, "pinned_offer_ids": ["2", "8"]}
    assert source.read_bytes() == before
    actual = etree.parse(demo)
    assert actual.getroot().get("date") == original.get("date")
    assert actual.xpath("//category/@id") == ["1", "2", "3", "4"]
    retained = actual.xpath("//offer")
    assert set(actual.xpath("//offer/@id")) == {"2", "3", "5", "6", "8", "9"}
    for row in retained:
        old = original.xpath(f"//offer[@id='{row.get('id')}']")[0]
        assert etree.tostring(row) == etree.tostring(old)
    assert len(list(read_feed(demo).offers)) == 6
    with pytest.raises(FileExistsError):
        catalog_demo_subset.export(source, demo, limit=1)
    with pytest.raises(FileExistsError):
        catalog_demo_subset.export(source, source, limit=1)


def test_invalid_offer_leaves_no_demo_artifact(tmp_path):
    source, demo = (tmp_path / name for name in ("input.xml.gz", "demo.xml"))
    make_feed(source, unknown=True)
    with pytest.raises(ValueError, match="Unknown offer category"):
        catalog_demo_subset.export(source, demo, limit=1)
    assert sorted(tmp_path.iterdir()) == [source]


def test_without_pins_prefers_available_priced_offers_then_input_order(tmp_path):
    source, demo = (tmp_path / name for name in ("input.xml.gz", "demo.xml"))
    make_feed(source)
    result = catalog_demo_subset.export(source, demo, limit=2)
    assert result["pinned_offer_ids"] == []
    assert set(etree.parse(demo).xpath("//offer/@id")) == {"1", "3", "4", "5", "6", "9"}


@pytest.mark.parametrize(("pins", "error"), [(("2", "3"), "More pinned offers than the limit"),
                                             (("missing",), "Pinned offer ID not found")])
def test_pin_constraints_fail_without_publishing_partial_demo(tmp_path, pins, error):
    source, demo = (tmp_path / name for name in ("input.xml.gz", "demo.xml"))
    make_feed(source)
    with pytest.raises(ValueError, match=error):
        catalog_demo_subset.export(source, demo, limit=1, pinned_offer_ids=pins)
    assert sorted(tmp_path.iterdir()) == [source]
