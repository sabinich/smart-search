import os
from dataclasses import dataclass, field
from decimal import Decimal

import pytest

from searchapp.catalog_addons import catalog_addons


def offer(oid, title, category, attrs, *, vendor='Acme', sku=None, **overrides):
    return {
        'offer_id': oid, 'doc_key': f'offer:{oid}', 'title': title, 'category': category,
        'category_id': 'cat', 'category_root_id': 'root', 'kind': 'hardware', 'family_id': None,
        'vendor': vendor, 'vendor_code': sku or f'SKU-{oid}', 'availability': True,
        'price': Decimal('100'), 'currency': 'RUB', 'url': f'https://store.softline.ru/acme/{oid}/',
        'image_url': None, 'attributes': attrs, **overrides,
    }


def printer(oid='p', model='Canon MF3010', **fields):
    return offer(oid, 'МФУ Canon MF3010', 'Принтеры и МФУ', {
        'Тип устройства': ['МФУ'], 'Модель принтера': [model], 'Печать': ['Черно-белая'],
        'Тип принтера': ['Лазерный'],
    }, vendor='Canon', **fields)


def cartridge(oid, model='Canon MF3010', *, attrs=None, **fields):
    return offer(oid, 'Картридж для принтера', 'Расходные материалы', {
        'Тип товара': ['Тонер-картридж'], 'Модель принтера': [model],
        'Производитель принтера': ['Canon'], 'Цвет': ['Черный'], **(attrs or {}),
    }, vendor='Ink House', **fields)


def monitor(oid='m', ports=('HDMI',), **fields):
    return offer(oid, 'Монитор Acme X90', 'Мониторы', {'Интерфейсы': list(ports)}, **fields)


def cable(oid, *, attrs=None, title='Кабель HDMI Acme', **fields):
    return offer(oid, title, 'Кабели, переходники, разъемы', {
        'Тип кабеля': ['Патч-корд'], 'Входной интерфейс': ['HDMI'], 'Выходной интерфейс': ['HDMI'],
        'Тип входного разъема': ['штекер (папа)'], 'Тип выходного разъема': ['штекер (папа)'], **(attrs or {}),
    }, **fields)


def ups(oid='u', *, model='RBC45', **fields):
    return offer(oid, 'ИБП APC Smart-UPS', 'ИБП (Источники бесперебойного питания)',
                 {'Совместимая батарея': [model]}, vendor='APC', **fields)


def battery(oid, *, sku='APCRBC45', vendor='APC', title=None, **fields):
    return offer(oid, title or f'Сменная батарея для ИБП {vendor} {sku}', 'Сменные батареи для ИБП',
                 {}, vendor=vendor, sku=sku, **fields)


@dataclass
class Rows:
    records: list

    def fetchall(self):
        return self.records


@dataclass
class Catalog:
    sources: list
    targets: list
    reads: list = field(default_factory=list)

    def execute(self, statement, params):
        self.reads.append(params)
        return Rows(self.sources if 'offer_ids' in params else self.targets)


def test_exact_typed_printer_model_has_directional_support_and_public_shape():
    base = printer(sku='5252B034')
    matched = cartridge('10', model='mf3010', sku='113729')
    conn = Catalog([base], [matched])
    result, = catalog_addons(conn, [{'offer_id': 'p', 'doc_key': 'offer:p'}])
    assert (result['offer_id'], result['relation'], result['evidence_kind']) == ('10', 'compatible_with', 'catalog_verified')
    assert (result['source_offer_id'], result['source_doc_key'], result['url'], result['evidence_url']) == (
        'p', 'offer:p', matched['url'], matched['url'],
    )
    assert result['target_kind'] == 'offer'
    assert result['evidence_detail']['source']['vendor_code'] == '5252B034'
    assert result['evidence_detail']['target']['fields']['Модель принтера'] == ['mf3010']
    assert result['evidence_detail']['source']['url'] == base['url']
    assert result['evidence_detail']['provenance'] == 'local_catalog_feed'
    assert result['evidence_detail']['target']['price'] == result['price'] == Decimal('100')
    assert result['evidence_detail']['target']['currency'] == result['currency'] == 'RUB'
    assert result['reason'].startswith('По данным каталога,') and 'MF3010' in result['reason']
    assert 'attributes' not in result


@pytest.mark.parametrize('target', [
    cartridge('1', 'Canon'),
    cartridge('2', 'Canon MF3010B'),
    cartridge('3', 'Canon MF3010 / MF3020'),
    cartridge('4', 'Canon MF3010', attrs={'Производитель принтера': ['HP']}),
    cartridge('5', 'Canon MF3010', attrs={'Тип товара': ['Тонер']}),
    cartridge('6', 'Canon MF3010', attrs={'Цвет': ['Голубой']}),
    cartridge('7', 'Canon MF3010', availability=False),
    cartridge('8', 'Canon MF3010', kind='unknown'),
    cartridge('9', 'Canon MF3010', license_type='подписка'),
    cartridge('10', 'Canon MF3010', family_id='variations'),
])
def test_printer_proof_abstains_for_nonexact_model_conflicting_vendor_or_variant(target):
    assert catalog_addons(Catalog([printer()], [target]), [{'offer_id': 'p'}]) == []


def test_no_model_evidence_from_primary_title_or_consumable_title():
    row = printer()
    del row['attributes']['Модель принтера']
    assert catalog_addons(Catalog([row], [cartridge('x')]), [{'offer_id': 'p'}]) == []
    other = cartridge('x', 'Canon', title_norm='Картридж для принтера Canon MF3010')
    assert catalog_addons(Catalog([printer()], [other]), [{'offer_id': 'p'}]) == []


def test_full_size_hdmi_port_and_two_plugs_are_programmatic_complements():
    base = monitor()
    target = cable('c')
    result, = catalog_addons(Catalog([base], [target]), [{'offer_id': 'm'}])
    assert (result['relation'], result['evidence_kind'], result['source_offer_id']) == ('complements', 'catalog_verified', 'm')
    assert result['evidence_detail']['source']['fields']['Интерфейсы'] == ['HDMI']
    assert result['evidence_detail']['target']['fields']['Входной интерфейс'] == ['HDMI']
    assert result['evidence_detail']['target']['fields']['Выходной интерфейс'] == ['HDMI']
    assert result['evidence_url'] == target['url']
    assert result['reason'].startswith('По данным каталога,')


def test_hdmi_title_can_prove_two_explicit_plugs_and_ranks_after_typed_proof():
    title = 'Кабель аудио-видео Acme A90 HDMI (m)/HDMI (m) 5 м'
    fallback = offer('a', title, 'Кабели, переходники, разъемы', {'Тип поставки': ['физическая']})
    cards = catalog_addons(Catalog([monitor()], [fallback, cable('z')]), [{'offer_id': 'm'}])
    assert [card['offer_id'] for card in cards] == ['z', 'a']
    assert cards[1]['evidence_detail']['rule'] == 'native_hdmi_cable'
    assert cards[1]['evidence_detail']['target']['fields'] == {'Заголовок карточки': [title]}


@pytest.mark.parametrize(('title', 'attrs'), [
    ('Кабель Acme HDMI/HDMI 5 м', {}),
    ('Кабель Acme HDMI (m) - HDMI (f)', {}),
    ('Кабель Acme HDMI (m) - mini HDMI (m)', {}),
    ('Кабель удлинитель Acme HDMI (m) - HDMI (m)', {}),
    ('Кабель Acme для устройств с HDMI (m) - HDMI (m)', {}),
    ('Кабель Acme BR2 вместо HDMI (m) - HDMI (m)', {}),
    ('Кабель Acme HDMI (m) - HDMI (m) в комплекте с переходником', {}),
    ('Набор с кабелем Acme HDMI (m) - HDMI (m)', {}),
    ('Кабель Acme HDMI (m) - HDMI (m)', {'Тип кабеля': ['Переходник']}),
    ('Кабель Acme HDMI (m) - HDMI (m)', {'Выходной интерфейс': ['VGA']}),
    ('Кабель Acme HDMI (m) - HDMI (m)', {'Тип входного разъёма': ['мама']}),
    ('Кабель Acme HDMI (m) - HDMI (m)', {'Входной интерфейс': ['без HDMI']}),
])
def test_hdmi_title_cannot_override_conflicts_or_imply_missing_plugs(title, attrs):
    target = offer('c', title, 'Кабели, переходники, разъемы', attrs)
    assert catalog_addons(Catalog([monitor()], [target]), [{'offer_id': 'm'}]) == []


@pytest.mark.parametrize(('declared', 'sku', 'vendor'), [
    ('RBC45', 'APCRBC45', 'APC'),
    ('APCRBC45', 'RBC45', 'APC'),
    ('BPT-22.3', 'BPT-22.3', 'Acme'),
])
def test_ups_uses_declared_replacement_model_and_exact_same_maker_sku(declared, sku, vendor):
    source = {**ups(model=declared), 'vendor': vendor}
    target = battery('b', sku=sku, vendor=vendor)
    card, = catalog_addons(Catalog([source], [target]), [{'offer_id': 'u', 'doc_key': 'offer:u'}])
    assert (card['source_offer_id'], card['offer_id'], card['relation']) == ('u', 'b', 'compatible_with')
    detail = card['evidence_detail']
    assert detail['rule'] == 'ups_replacement_battery'
    assert detail['source']['fields'] == {'Совместимая батарея': [declared]}
    assert detail['target']['fields']['Артикул производителя'] == [sku]
    assert detail['target']['price'] == card['price']
    assert catalog_addons(Catalog([target], [source]), [{'offer_id': 'b'}]) == []


@pytest.mark.parametrize('target', [
    battery('b', sku='APCRBC451'),
    battery('b', sku='APCRBC45-XL'),
    battery('b', sku='APCRBC45', title='Сменная батарея для ИБП APC RBC46'),
    battery('b', sku='OTHER-1', title='Сменная батарея для ИБП APC APCRBC45'),
    battery('b', vendor='Delta'),
    battery('b', title='Кабель подключения батареи для ИБП APC APCRBC45'),
    battery('b', title='Батарея для ИБП APC APCRBC45, аналог стороннего производителя'),
    battery('b', title='Батарея для ИБП APC вместо APCRBC45'),
    battery('b', price=None),
    battery('b', availability=False),
    battery('b', license_type='подписка'),
])
def test_ups_abstains_for_similar_or_unpriced_wrong_type_replacements(target):
    assert catalog_addons(Catalog([ups()], [target]), [{'offer_id': 'u'}]) == []


def test_ups_abstains_when_replacement_model_is_missing_or_ambiguous():
    target = battery('b')
    for attributes in ({}, {'Совместимая батарея': ['RBC45', 'RBC46']}, {'Совместимая батарея': ['RBC45/RBC46']}):
        source = {**ups(), 'title': 'ИБП APC RBC45', 'attributes': attributes}
        assert catalog_addons(Catalog([source], [target]), [{'offer_id': 'u'}]) == []
    quoted = {**ups(), 'price': None}
    assert catalog_addons(Catalog([quoted], [target]), [{'offer_id': 'u'}]) == []
    assert catalog_addons(Catalog([ups(model='12 V')], [battery('b', sku='12 V')]), [{'offer_id': 'u'}]) == []
    accessory = {**ups(), 'title': 'ИБП APC сменный батарейный модуль'}
    assert catalog_addons(Catalog([accessory], [target]), [{'offer_id': 'u'}]) == []


@pytest.mark.parametrize('price', [None, Decimal(0), Decimal(-1), Decimal('NaN'), Decimal('Infinity')])
def test_target_requires_a_finite_positive_catalog_price(price):
    targets = [cable('c', price=price), cartridge('p-addon', price=price)]
    assert catalog_addons(Catalog([monitor(), printer()], targets), [{'offer_id': 'm'}, {'offer_id': 'p'}]) == []


@pytest.mark.parametrize('target', [
    cable('1', attrs={'Тип кабеля': ['Переходник']}),
    cable('2', attrs={'Выходной интерфейс': ['DisplayPort']}),
    cable('3', attrs={'Выходной интерфейс': ['mini HDMI']}),
    cable('4', attrs={'Выходной разъем': ['19-pin header']}),
    cable('5', attrs={'Тип выходного разъема': ['разъем (мама)']}),
    cable('6', attrs={'Тип входного разъема': []}),
    cable('7', title='Адаптер Acme HDMI на DisplayPort'),
    cable('8', kind='software'),
])
def test_cable_requires_unambiguous_own_type_and_both_typed_plugs(target):
    assert catalog_addons(Catalog([monitor()], [target]), [{'offer_id': 'm'}]) == []


@pytest.mark.parametrize('ports', [('Mini HDMI',), ('HDMI OUT',), ('HDMI опционально',), ('DisplayPort',)])
def test_monitor_typing_requires_a_native_full_size_hdmi_port(ports):
    assert catalog_addons(Catalog([monitor(ports=ports)], [cable('c')]), [{'offer_id': 'm'}]) == []


def test_desktop_needs_positive_typed_hdmi_port_count_and_role():
    desktop = offer('d', 'ПК Acme Desk', 'Десктопы', {'РазъёмыHDMI': ['1']})
    row, = catalog_addons(Catalog([desktop], [cable('c')]), [{'offer_id': 'd'}])
    assert row['source_offer_id'] == 'd'
    assert row['evidence_detail']['source']['fields']['РазъёмыHDMI'] == ['1']
    desktop['attributes']['РазъёмыHDMI'] = ['0']
    assert catalog_addons(Catalog([desktop], [cable('c')]), [{'offer_id': 'd'}]) == []


def test_primary_is_pinned_to_stocked_offer_and_doc_key_and_targets_are_deduped():
    base = monitor()
    target1 = cable('1', sku='same')
    target2 = cable('2', sku='same')
    target3 = cable('3')
    conn = Catalog([base], [target1, target2, target3])
    primary = [{'offer_id': 'm', 'doc_key': 'wrong-doc'}]
    assert catalog_addons(conn, primary) == []
    assert len(conn.reads) == 1
    primary = [{'offer_id': 'm', 'doc_key': 'offer:m'}, {'offer_id': '3', 'doc_key': 'offer:3'}]
    assert [r['offer_id'] for r in catalog_addons(conn, primary, limit=2)] == ['1']
    base['availability'] = False
    assert catalog_addons(conn, primary) == []


def test_unpinned_or_empty_primary_needs_no_db_roundtrip():
    assert catalog_addons(None, [{'doc_key': 'family:10'}, {}]) == []
    assert catalog_addons(None, [{'offer_id': 'm'}], limit=0) == []


def test_target_model_declared_with_brand_can_pin_itself():
    target = cartridge('c', attrs={'Производитель принтера': []})
    result, = catalog_addons(Catalog([printer()], [target]), [{'offer_id': 'p'}])
    assert result['source_offer_id'] == 'p'
    target['attributes']['Модель принтера'] = ['MF3010']
    assert catalog_addons(Catalog([printer()], [target]), [{'offer_id': 'p'}]) == []


def test_unqualified_port_count_cannot_override_the_declared_monitor_connector():
    base = monitor(ports=('Mini HDMI',))
    base['attributes']['Разъемы HDMI'] = ['1']
    assert catalog_addons(Catalog([base], [cable('c')]), [{'offer_id': 'm'}]) == []


def test_limit_prioritizes_model_verified_cartridge_over_connector_couse():
    conn = Catalog([monitor(), printer()], [cable('c'), cartridge('a')])
    result = catalog_addons(conn, [{'offer_id': 'm'}, {'offer_id': 'p'}], limit=1)
    assert [(r['offer_id'], r['source_offer_id']) for r in result] == [('a', 'p')]


@pytest.mark.skipif(not os.environ.get('GRAPH_TEST_DSN'), reason='GRAPH_TEST_DSN enables read-only SQL checks')
def test_exact_compatible_match_through_postgresql_queries():
    import json

    import psycopg
    from psycopg.rows import dict_row

    records = [printer(), cartridge('good'), cartridge('wrong', 'Canon MF3010B'), cartridge('quote', price=None),
               cartridge('sold', availability=False), cartridge('hidden', searchable=False),
               cartridge('licensed', license_type='подписка'), ups(), battery('b'),
               battery('b-sold', availability=False), monitor(),
               offer('c', 'Кабель Acme A90 HDMI (m)/HDMI (m) 3 м', 'Кабели, переходники, разъемы', {})]
    for record in records:
        record.update(category_id=record['category'], available=record['availability'])
    fixture = json.dumps(records, default=str)
    source_relation = """
        WITH catalog_offers AS (
            SELECT offer.*, lower(vendor_code) AS vendor_code_norm
            FROM jsonb_to_recordset(%(fixture)s::jsonb) AS offer(
                offer_id text, doc_key text, family_id text, title text, vendor text, vendor_code text,
                category_id text, kind text, available bool, price numeric, currency text, url text,
                image_url text, attributes jsonb, license_type text, duration text, searchable bool
            )
        ), catalog_categories AS (
            SELECT DISTINCT category_id, category_id AS name, 'root'::text AS root_id FROM catalog_offers
        ), search_documents AS (
            SELECT doc_key, kind, coalesce(searchable, true) AS has_available FROM catalog_offers
        )
    """
    with psycopg.connect(os.environ['GRAPH_TEST_DSN'], row_factory=dict_row) as connection:
        connection.execute('SET TRANSACTION READ ONLY')

        class CteCatalog:
            def execute(self, query, params):
                return connection.execute(source_relation + query, {'fixture': fixture, **params})

        cards = catalog_addons(CteCatalog(), [{'offer_id': oid, 'doc_key': f'offer:{oid}'} for oid in ('p', 'u', 'm')])
        assert [(r['source_offer_id'], r['offer_id'], r['relation']) for r in cards] == [
            ('p', 'good', 'compatible_with'), ('u', 'b', 'compatible_with'), ('m', 'c', 'complements'),
        ]


def test_notebook_can_have_a_verified_monitor_video_cable_and_wired_network():
    notebook = offer('n', 'Ноутбук Acme X10', 'Ноутбуки', {
        'Разъёмы HDMI': ['1'], 'Разъемы DisplayPort': ['1'], 'Разъемы RJ45': ['1'],
    })
    dp_cable = offer('dp', 'Кабель Acme DisplayPort (m) - DisplayPort (m)', 'Кабели, переходники, разъемы', {})
    network = offer('net', 'Патч-корд Acme', 'Кабели, переходники, разъемы', {
        'Тип кабеля': ['Патч-корд'], 'Входной разъем': ['RJ45'], 'Выходной разъем': ['RJ45'],
        'Тип входного разъема': ['штекер'], 'Тип выходного разъема': ['штекер'],
    })
    targets = [cable('c1'), cable('c2'), cable('c3'), monitor(), dp_cable, network]
    cards = catalog_addons(Catalog([notebook], targets), [{'offer_id': 'n'}], 3)
    assert {card['offer_id'] for card in cards} == {'c1', 'm', 'net'}
    assert {card['evidence_detail']['rule'] for card in cards} == {
        'native_hdmi_cable', 'external_display', 'ethernet_patch_cord',
    }
    assert all(card['source_offer_id'] == 'n' for card in cards)
    assert next(card for card in cards if card['offer_id'] == 'm')['evidence_detail']['target']['fields'] == {
        'Интерфейсы': ['HDMI'],
    }


@pytest.mark.parametrize(('fields', 'title', 'attrs', 'matched'), [
    ({'Интерфейсы': ['DisplayPort 1.4']}, 'Кабель Acme DisplayPort (m) - DisplayPort (m)', {}, True),
    ({'Интерфейсы': ['DisplayPort']}, 'Кабель Acme miniDisplayPort (m) - DisplayPort (m)', {}, False),
    ({'Интерфейсы': ['DisplayPort']}, 'Кабель Acme DisplayPort (m) - DisplayPort (m)', {'Выходной разъем': ['USB-C']}, False),
    ({'Интерфейсы': ['DisplayPort по USB-C']}, 'Кабель Acme DisplayPort (m) - DisplayPort (m)', {}, False),
    ({'Интерфейсы': ['DisplayPort', 'без DisplayPort']}, 'Кабель Acme DisplayPort (m) - DisplayPort (m)', {}, False),
])
def test_full_size_displayport_needs_connector_evidence_at_both_ends(fields, title, attrs, matched):
    base = {**monitor(), 'attributes': fields}
    target = offer('dp', title, 'Кабели, переходники, разъемы', attrs)
    cards = catalog_addons(Catalog([base], [target]), [{'offer_id': 'm'}])
    assert bool(cards) is matched


def test_notebook_hdmi_count_cannot_override_a_different_declared_connector():
    base = offer('n', 'Ноутбук Acme X10', 'Ноутбуки', {
        'Разъемы HDMI': ['1'], 'Выходной разъем': ['Micro HDMI'],
    })
    assert catalog_addons(Catalog([base], [cable('c'), monitor()]), [{'offer_id': 'n'}]) == []


def test_canon_ink_uses_documented_models_and_canonical_parts_as_one_family():
    base = {**printer(model="Canon G2410"), "title": "Canon PIXMA G2410", "attributes": {
        "Тип устройства": ["МФУ"], "Модель принтера": ["Canon G2410"], "Печать": ["Цветная"],
        "Тип принтера": ["Струйный"],
    }}
    def ink(oid, sku, color, **kwargs):
        return offer(oid, f"Картридж {color} Canon GI-490, {sku}", "Расходные материалы", {
            "Тип товара": ["Картридж"], "Модель принтера": ["Canon"],
            "Производитель принтера": ["Canon"], "Цвет": [color],
        }, sku=sku, **kwargs)

    black = ink("black", "0663C001", "Черный", vendor="Canon")
    yellow = ink("yellow", "0666C001", "Желтый", vendor="Canon")
    targets = [black, yellow, ink("wrong-sku", "0666C002", "Желтый", vendor="Canon"),
               ink("wrong-color", "0664C001", "Желтый", vendor="Canon"),
               ink("third-party", "0665C001", "Пурпурный", vendor="Other")]
    cards = catalog_addons(Catalog([base], targets), [{"offer_id": base["offer_id"]}])
    assert {card["offer_id"] for card in cards} == {"black", "yellow"}
    assert {card["hardware_family"] for card in cards} == {"canon:gi-490"}
    assert cards[0]["evidence_url"].endswith("/pixma-g2410/specifications/")
    base["attributes"]["Модель принтера"] = ["Canon G2410B"]
    assert catalog_addons(Catalog([base], targets), [{"offer_id": base["offer_id"]}]) == []


def test_switch_requires_rj45_not_an_optical_ethernet_interface():
    copper = offer("switch", "Коммутатор Acme", "Коммутаторы", {"Интерфейсы Uplink": ["RJ45", "SFP+"]})
    optical = {**copper, "attributes": {"Интерфейсы Uplink": ["SFP", "Gigabit Ethernet"]}}
    wire = offer("wire", "Патч-корд Acme", "Кабели, переходники, разъемы", {
        "Тип кабеля": ["Патч-корд"], "Входной разъем": ["RJ-45"], "Выходной разъем": ["RJ45"],
        "Тип входного разъема": ["штекер"], "Тип выходного разъема": ["штекер"],
    })
    [card] = catalog_addons(Catalog([copper], [wire]), [{"offer_id": "switch"}])
    assert card["evidence_detail"]["source"]["fields"] == {"Интерфейсы Uplink": ["RJ45"]}
    assert catalog_addons(Catalog([optical], [wire]), [{"offer_id": "switch"}]) == []


def test_input_mini_hdmi_never_proves_a_full_size_output_and_contradictory_rj45_abstains():
    base = offer("nb", "Ноутбук Acme", "Ноутбуки", {"Разъёмы HDMI": ["1"], "Входной разъём": ["Micro HDMI"]})
    assert catalog_addons(Catalog([base], [cable("hdmi"), monitor()]), [{"offer_id": "nb"}]) == []
    switch = offer("switch", "Коммутатор Acme", "Коммутаторы", {"Интерфейсы Uplink": ["RJ45", "без RJ45"]})
    patch = offer("patch", "Патч-корд Acme", "Кабели, переходники, разъемы", {
        "Тип кабеля": ["Патч-корд"], "Входной разъем": ["RJ45"], "Выходной разъем": ["RJ45"],
        "Тип входного разъема": ["штекер"], "Тип выходного разъема": ["штекер"],
    })
    assert catalog_addons(Catalog([switch], [patch]), [{"offer_id": "switch"}]) == []


def test_active_power_renegotiates_standard_and_rejects_passive_or_underpowered_switch():
    from searchapp.catalog_addons import _active_poe, _access_point

    assert _active_poe({"ПредоставлениеPoE": ["PoE (IEEE 802.3af)"]}) == {"af"}
    assert _active_poe({"Предоставление PoE": ["PoE+ (802.3at)"]}) == {"af", "at"}
    assert not _active_poe({"Предоставление PoE": ["Passive PoE 24 V"]})
    assert not _active_poe({"Предоставление PoE": ["Без 802.3at"]})
    assert _access_point({"vendor": "TP-LINK", "vendor_code": "EAP115", "title": "Точка доступа TP-LINK EAP115"}) == "af"
    assert _access_point({"vendor": "TP-LINK", "vendor_code": "EAP660 HD", "title": "Точка доступа TP-LINK EAP660"}) == "at"
    assert not _access_point({"vendor": "TP-LINK", "vendor_code": "EAP110", "title": "Точка доступа TP-LINK EAP110"})
    assert not _access_point({"vendor": "TP-LINK", "vendor_code": "EAP115", "title": "Инжектор для точки доступа EAP115"})
