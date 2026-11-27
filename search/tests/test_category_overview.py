from types import SimpleNamespace

from searchapp.api import catalog_turn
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
