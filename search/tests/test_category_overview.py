from types import SimpleNamespace

from searchapp.api import catalog_turn, task_scope
from searchapp.category_overview import CategoryOverview
from searchapp.normalize import interpret


def overview():
    labels = [('a', 'Операционные системы Linux & Unix', 'software'),
              ('b', 'Российские операционные системы', 'software'),
              ('c', 'Программы для Linux', 'software'), ('m', 'Мониторы', 'hardware'),
              ('s', 'Сумки для мониторов', 'hardware'), ('z', 'Тепловизоры', 'hardware')]
    rows = [dict(category_id=cid, name=name, kind=kind) for cid, name, kind in labels]
    return CategoryOverview(rows, {})


def test_owner_class_cross_script_and_unambiguous_typo():
    index = overview()
    for phrase in ('Linux', 'линукс', 'linxu', 'unix'):
        assert index.match(phrase).category_ids == ('a', 'b')
    for phrase in ('монитор', 'мониторы', 'monitor', 'монитро'):
        assert index.match(phrase).category_ids == ('m',)
    assert index.match('тепловизор').category_ids == ('z',)
    for phrase in ('qzxvzzpq', 'утилита для Linux', 'не монитор', 'Монитор XYZ', 'Linux Windows'):
        assert index.match(phrase) is None


def test_overview_preserves_explicit_filters_and_uses_the_tighter_budget():
    state = SimpleNamespace(browse_catalog=SimpleNamespace(overview=overview()))
    def turn(query, filters):
        return catalog_turn(None, query, None, filters, interpret(query), state)
    item = turn('монитор до 15000 рублей', {'min_price': 300, 'max_price': 19000, 'vendor': 'acer'})
    assert item.scope == dict(category_id=['m'], kind='hardware', min_price=300, max_price=15000, vendor='acer')
    assert turn('линукс', {'kind':'hardware'}).prompt['status'] == 'no_match'
    assert turn('линукс', {'license_type':'техподдержка'}).prompt['primary'] == []
    assert turn('Linux', {'available':False, 'license_type':['подписка', 'продление']}).scope == {
        'category_id':['a','b'], 'kind':'software','license_type':['подписка'], 'available':False}


def test_corroborating_offer_text_only_applies_to_the_named_hardware_section():
    sections = overview()
    assert sections.match("Мониторы").exact_section
    assert not sections.match("Linux").exact_section
    mixed = CategoryOverview([dict(category_id="a", name="Шнуры и переходники", kind="hardware")], {})
    assert not mixed.match("шнуры").exact_section


def test_transliterated_edit_and_wrong_layout_keep_the_original_budget():
    index = overview()
    for raw in ("линус", "linus", "дштгч", "kbyerc", "линyкс"):
        topic = index.match(raw)
        assert topic.category_ids == ("a", "b")
        assert topic.correction(f"{raw} до 15000 рублей") == "Linux до 15000 рублей"
    for raw in ("Linux", "линукс"):
        assert index.match(raw).correction(raw) is None
    for raw in ("артикул LIN-1000", "Kali Linux", "линукс или unix", "ли"):
        assert index.match(raw) is None


def test_compound_class_recovers_edits_without_consuming_the_specification():
    index = CategoryOverview([
        dict(category_id="a", name="Флешки USB", kind="hardware"),
        dict(category_id="b", name="Моноблоки", kind="hardware"),
        dict(category_id="c", name="Складские весы", kind="hardware"),
        dict(category_id="d", name="Подставки для ноутбуков", kind="hardware"),
    ], {})
    for raw, category, corrected in (
        ("aktirb USB", "a", "флешки USB"),
        ("vjyj,kjrb", "b", "моноблоки"),
        ("складские всесы", "c", "складские весы"),
        ("флешкиusb", "a", "флешки usb"),
        ("Подставки для noutbukov", "d", "Подставки для ноутбуков"),
    ):
        topic = index.match(raw)
        assert topic.category_ids == (category,)
        assert topic.correction(f"{raw} до 15000 рублей").casefold() == f"{corrected} до 15000 рублей".casefold()
    for query in ("Флешки USB 32", "моноблоки Dell", "не складские весы", "флешки или моноблоки"):
        assert index.match(query) is None


def test_bare_sku_is_never_treated_as_a_category_spelling():
    section = CategoryOverview([dict(category_id="w", name="WiFi 6E", kind="hardware")], {})
    state = SimpleNamespace(browse_catalog=SimpleNamespace(overview=section))
    # Category recovery could otherwise conflate separators when given a clean class.
    assert section.match("WiFi 6E").category_id == "w"
    assert catalog_turn(None, "WIFI6-E", None, {}, interpret("WIFI6-E"), state) is None


def test_task_selection_intersects_host_category_and_preserves_draft(monkeypatch):
    roots = {"rooms": ["rooms", "70824", "subtype"], "70824": ["70824", "subtype"], "subtype": ["subtype"]}
    monkeypatch.setattr("searchapp.api.category_scope", lambda conn, ids: [
        sub for cid in ids for sub in roots.get(cid, [cid])
    ])
    query = "Lenovo до 60000 рублей"
    selected, filters = task_scope(None, "laptops", query, {"category_id": "rooms", "available": True})
    assert selected == query
    assert filters == {"kind": "hardware", "category_id": ["70824"], "available": True}
    assert task_scope(None, "laptops", query, {"category_id": "subtype"})[1]["category_id"] == ["subtype"]
    assert task_scope(None, "laptops", query, {"category_id": "650"}) == (query, None)
    assert task_scope(None, "laptops", query, {"kind": "software"}) == (query, None)
    assert task_scope(None, "laptops", "Нужен товар", {})[0] == "ноутбук"

    for draft in ("Нужен товар до 15000 рублей", "до 15000 рублей"):
        resolved, scoped = task_scope(None, "laptops", draft, {"max_price": 19000})
        assert resolved == "ноутбук" and scoped["max_price"] == 15000
