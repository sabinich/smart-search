from dataclasses import FrozenInstanceError

import pytest

from searchapp.offer_facts import compatibility_terms, extract_offer_facts, interface_terms


def test_primary_identity_uses_product_type_and_drops_referenced_host():
    facts = extract_offer_facts(
        'Cactus CS-CF237X для принтера HP LaserJet M607dn', 'Cactus',
        {'Тип товара': ['Картридж'], 'Тип продукта': ['электроника'],
         'Модель принтера': ['HP LaserJet M607dn'], 'Цвет': ['черный']},
        'Поддерживаемый принтер HP LaserJet M607dn с интерфейсом USB-C.',
    )
    assert facts.identity == 'cactus cs-cf237x картридж'
    assert facts.compatibility == frozenset({'m607dn'})
    assert facts.interfaces == frozenset()


@pytest.mark.parametrize(('title', 'identity'), [
    ('для ИБП Irbis Network Communication Card ISNC1000P', 'irbis network communication card isnc1000p'),
    ('Сменная батарея для ИБП Delta DT 1226', 'сменная батарея delta dt 1226'),
    ('Батарейный модуль для ИБП APC Smart-UPS SMT1500I', 'батарейный модуль'),
    ('Кулер Процессорный Deepcool для CPU AG620 BK', 'кулер процессорный deepcool ag620 bk'),
])
def test_generic_catalog_prefix_preserves_accessory_own_identity(title, identity):
    vendor = 'Delta' if 'Delta' in title else ''
    assert extract_offer_facts(title, vendor, {}, '').identity == identity


def test_explicit_purpose_without_description_topic_co_mentions():
    facts = extract_offer_facts(
        'Адаптер Acme M30 для записи видео', 'Acme',
        {'Назначение': ['для видеоконференций', 'Для записи видео', 'не указано'],
         'Особенности': ['для игр']},
        'В обзоре упоминаются стриминг и видеонаблюдение. '
        'Устройство предназначено для подключения внешнего дисплея.',
    )
    assert facts.purpose == ('для записи видео', 'для видеоконференций', 'для подключения внешнего дисплея')


def test_interface_aliases_are_canonical_and_specific():
    assert interface_terms('HDMI, USB 3.2 Type‑C, RJ-45, SFP+, SFP28, PCI Express, Wi‑Fi 6E') == frozenset({
        'hdmi', 'usb-c', 'rj45', 'sfp+', 'sfp28', 'pcie', 'wifi',
    })
    assert interface_terms('Generic-HDMI-300 / Gigabit Ethernet / M.2 / 2xUSB-A') == frozenset({
        'ethernet', 'm.2', 'usb-a',
    })


def test_interfaces_use_owned_title_typed_values_and_specification():
    facts = extract_offer_facts(
        'Адаптер Acme A50 USB-C', 'Acme',
        {'Интерфейсы Uplink': ['SFP+'], 'Выходной разъем': ['RJ45'],
         'РазъемыHDMI': ['1'], 'Особенности': ['DisplayPort']},
        'Порты: 2 × USB 3.0, HDMI. Разъемы подключаемого монитора: VGA.',
    )
    assert facts.interfaces == frozenset({'usb-c', 'sfp+', 'rj45', 'hdmi', 'usb'})


def test_inventory_style_specification_is_owned():
    facts = extract_offer_facts(
        'IP-телефон FANVIL H4W', 'FANVIL', {},
        'SIP-аккаунты:2, кодеки:G.711a/u, G.722, G.726, iLBC, '
        '1 × RJ45 (100Mb/s), Wi-Fi 802.11ac',
    )
    assert facts.interfaces == frozenset({'rj45', 'wifi'})


def test_directions_require_typed_connectors_and_scope_exclusions():
    facts = extract_offer_facts(
        'Медиаконвертер Acme с HDMI', 'Acme',
        {'Входной разъём': ['RJ45', 'HDMI'], 'Выходной интерфейс': ['SFP+', 'без HDMI'],
         'Интерфейсы': ['USB-C'], 'Тип входного разъема': ['VGA']},
        'Порты: USB-A.',
    )
    assert facts.input_interfaces == frozenset({'rj45', 'hdmi'})
    assert facts.output_interfaces == frozenset({'sfp+'})
    assert facts.interfaces == frozenset({'rj45', 'hdmi', 'sfp+', 'usb-c', 'usb-a'})


@pytest.mark.parametrize(('title', 'attributes', 'description'), [
    ('Кабель Acme для устройства с HDMI и USB-C', {}, 'В комплекте переходник RJ45.'),
    ('Устройство XYZ-HDMI-USB-C', {'Особенности': ['RJ45']}, 'Упоминается поддержка Wi-Fi у другой модели.'),
    ('Устройство Acme (HDMI опционально)', {'Разъемы Type-C': ['0']}, 'Адаптер: HDMI; Монитор оснащен VGA.'),
    ('Плата Acme', {}, 'Для подключения используйте кабель HDMI, USB-C или DisplayPort.'),
    ('Док-станция Acme', {}, 'Интерфейсы совместимого компьютера: HDMI, USB-C.'),
])
def test_references_options_and_zero_counts_do_not_establish_interfaces(title, attributes, description):
    assert extract_offer_facts(title, 'Acme', attributes, description).interfaces == frozenset()


def test_negation_spans_a_list_and_explicit_positive_can_follow():
    facts = extract_offer_facts(
        'Док-станция без HDMI и DisplayPort, но с USB-C', '',
        {'Разъемы HDMI': ['1'], 'Протоколы Wi-Fi': ['Нет']},
        'Порты: RJ45. USB-A не предусмотрен.',
    )
    assert facts.interfaces == frozenset({'usb-c', 'rj45'})
    assert facts.negative_interfaces == frozenset({'hdmi', 'displayport', 'wifi', 'usb-a'})
    assert interface_terms('без HDMI и DisplayPort, но с USB-C') == frozenset({'usb-c'})


def test_compatibility_uses_specific_forward_targets():
    facts = extract_offer_facts(
        'Кулер Acme K120', 'Acme',
        {'Совместимый сокет': ['Socket AM5', 'LGA 1700'], 'Модель': ['K120'],
         'Совместимые модели': ['ASUS B650E-F'], 'Совместимая архитектура/платформа': ['Windows 11']},
        'Устройство совместимо с Socket AM4 и не поддерживает LGA 1200. '
        'На фото материнская плата Z690-A.',
    )
    assert facts.compatibility == frozenset({'am4', 'am5', 'lga1700', 'b650e-f', 'windows11'})
    assert compatibility_terms('кулер для АМ5 / LGA-1700 / ASUS B650E-F') == frozenset({
        'am5', 'lga1700', 'b650e-f',
    })


def test_support_relations_can_be_outbound_in_either_product_role():
    ups = extract_offer_facts('ИБП APC SMT1500I', 'APC', {'Совместимая батарея': ['RBC7']}, '')
    battery = extract_offer_facts('Батарея Acme RBC7 для ИБП APC SMT1500I', 'Acme', {}, '')
    assert ups.compatibility == frozenset({'rbc7'})
    assert battery.compatibility == frozenset({'smt1500i'})
    assert battery.identity == 'батарея acme rbc7'


@pytest.mark.parametrize(('title', 'vendor', 'identity', 'targets'), [
    ('Сменная батарея для ИБП CyberPower RBP0164', 'CyberPower', 'сменная батарея cyberpower rbp0164', set()),
    ('Сменная батарея для ИБП APC Батареи ИБП SMX120', 'APC', 'сменная батарея apc батареи ибп smx120', set()),
    ('Мышь Xiaomi Wireless Mouse Lite 2 USB для ноутбука (BHR8916GL)', 'Xiaomi',
     'мышь xiaomi wireless mouse lite 2 usb (bhr8916gl)', set()),
    ('Кулер Acme K50 для процессора AMD Ryzen 5 7600X', 'Acme', 'кулер acme k50', {'ryzen57600x'}),
    ('Чехол Redline для Xiaomi Poco F3 УТ000025426 черный', 'Redline', 'чехол redline', {'pocof3'}),
    ('Картридж Acme для HP M607DN (CS-CF237X)', 'Acme', 'картридж acme', {'m607dn'}),
    ('Защитное стекло для экрана Samsung araree by KDLAB для Samsung Galaxy A12 прозрачная 1шт. (GP-TTA125KDATR)',
     'KDLAB', 'защитное стекло samsung araree by kdlab', {'galaxya12'}),
])
def test_generic_hosts_and_accessory_qualifiers_do_not_create_targets(title, vendor, identity, targets):
    facts = extract_offer_facts(title, vendor, {}, '')
    assert facts.identity == identity
    assert facts.compatibility == frozenset(targets)


def test_explicit_phone_model_does_not_become_own_identity():
    facts = extract_offer_facts('Чехол BoraSCO для Apple iPhone 13 Pro Max', 'BORASCO', {}, '')
    assert facts.identity == 'чехол borasco'
    assert facts.compatibility == frozenset({'iphone13promax'})


@pytest.mark.parametrize(('label', 'expected'), [
    ('CRS326-24G-2S+RM', {'crs326-24g-2s+rm'}),
    ('XR_500.2#R+', {'xr_500.2#r+'}),
    ('C9300-24T/01', {'c9300-24t/01'}),
    ('9PX3000IRT2U', {'9px3000irt2u'}),
    ('M607DN/M608DN', {'m607dn', 'm608dn'}),
])
def test_explicit_model_identifiers_preserve_sku_punctuation(label, expected):
    assert compatibility_terms(label) == frozenset(expected)
    facts = extract_offer_facts('Модуль Acme for MikroTik ' + label, 'Acme', {}, '')
    assert facts.compatibility == frozenset(expected)
    assert facts.identity == 'модуль acme'


def test_socket_schema_and_socket_label_are_explicit():
    board = extract_offer_facts('Материнская плата ASUS B650', 'ASUS', {'Сокет': ['Socket AM5']}, '')
    cooler = extract_offer_facts('Кулер Deepcool Assassin 4S Soc-AM5/AM4/1151/1200/2066/1700', 'Deepcool', {}, '')
    assert board.compatibility == frozenset({'am5'})
    assert cooler.compatibility == frozenset({'am5', 'am4', 'lga1151', 'lga1200', 'lga2066', 'lga1700'})


def test_compatibility_does_not_follow_shared_models_or_a_third_party_claim():
    facts = extract_offer_facts(
        'Материнская плата Acme Z690-A', 'Acme', {'Модель принтера': ['Canon'], 'Модель': 'Z690-A'},
        'Сравниваемая плата M500 совместима с LGA 1700. Данное устройство не совместимо с AM5.',
    )
    assert facts.compatibility == frozenset()


def test_supported_protocol_and_link_rate_are_not_target_models():
    facts = extract_offer_facts(
        'Сетевая карта Acme', 'Acme', {}, 'Устройство поддерживает 2.5G Ethernet и RFC1628.',
    )
    assert facts.interfaces == frozenset({'ethernet'})
    assert facts.compatibility == frozenset()


def test_negative_compatibility_and_different_target_shapes_stay_excluded():
    facts = extract_offer_facts(
        'Кулер Acme не совместим с Socket AM5', 'Acme',
        {'Совместимость': ['не совместим с AM4, B650E-F и Windows 11']},
        '',
    )
    assert facts.compatibility == frozenset()
    assert compatibility_terms('без AM5, B650E-F и Windows 11') == frozenset()


def test_description_clauses_keep_third_party_accessories_out_of_owned_specs():
    facts = extract_offer_facts(
        'Адаптер Acme AU200', 'Acme', {},
        'Порты: USB-C, HDMI (через внешний адаптер). '
        'Поддерживаемый компьютер: AC300, разъем RJ45. '
        'Устройство имеет DisplayPort., Для подключения требуется HDMI.',
    )
    assert facts.interfaces == frozenset({'usb-c', 'displayport'})
    assert facts.compatibility == frozenset()


@pytest.mark.parametrize(('title', 'attributes', 'description', 'expected'), [
    ('Сканер Acme', {'Автоподатчик': ['Да']}, '', {'adf'}),
    ('Сканер Acme', {'Автоподатчик': True, 'Двустороннее сканирование': False}, '', {'adf'}),
    ('Сканер Acme', {'Двустороннее сканирование': ['есть']}, '', {'duplex_scan'}),
    ('МФУ Acme A4 Duplex', {'Состав МФУ': ['Печать', 'Сканирование']}, '', set()),
    ('МФУ Acme', {'Состав МФУ': ['Сканирование', 'Автоподатчик', 'Двусторонняя печать']}, '', {'adf'}),
    ('Сканер HP ScanJet Enterprise 7000', {}, '150 стр./мин., автоподача двухсторонняя', {'adf', 'duplex_scan'}),
    ('Ricoh fi-8150, А4, двустороннее устройство АПД, USB', {}, '', {'adf', 'duplex_scan'}),
    ('Сканер Avision AD120, ДАПД 50 листов', {}, '', {'adf', 'duplex_scan'}),
    ('Сканер Avision', {}, 'Устройство оснащено АПД, но без двустороннего сканирования.', {'adf'}),
    ('МФУ Acme без ADF', {'Автоподатчик': ['Да']}, 'Дополнительно предлагается автоподатчик.', set()),
    ('МФУ Acme', {}, 'Автоподатчик опционально, двустороннее сканирование с внешним модулем.', set()),
    ('МФУ Acme', {}, 'Автоподатчик: нет. Двустороннее сканирование: нет.', set()),
    ('МФУ Acme', {'Двусторонняя печать': ['Да']}, 'Другая модель поддерживает двустороннее сканирование.', set()),
])
def test_scan_capabilities_are_independent_and_offer_owned(title, attributes, description, expected):
    facts = extract_offer_facts(title, '', attributes, description)
    assert facts.capabilities == frozenset(expected)


def test_insertable_module_does_not_inherit_the_host_switch():
    module = extract_offer_facts('Трансивер Acme SFP+ для коммутатора Cisco C9200L', 'Acme', {}, '')
    switch = extract_offer_facts('Коммутатор Cisco C9200L с SFP+', 'Cisco', {}, '')
    converter = extract_offer_facts('Медиаконвертер Acme RJ45/SFP+', 'Acme', {}, '')
    assert module.identity == 'трансивер acme sfp+'
    assert switch.identity == 'коммутатор cisco c9200l с sfp+'
    assert converter.identity == 'медиаконвертер acme rj45/sfp+'
    assert module.compatibility == frozenset({'c9200l'})


def test_included_module_does_not_become_a_switchs_primary_identity():
    switch = extract_offer_facts('Коммутатор Acme A320 с SFP+ трансивером', 'Acme', {}, '')
    assert switch.identity == 'коммутатор acme a320'
    assert switch.interfaces == frozenset()


@pytest.mark.parametrize(('title', 'attributes', 'description', 'expected'), [
    ('Кулер Процессорный Thermalright Водяное охлаждение Aqua Elite', {'Совместимый сокет': ['AM5']}, '', {'liquid_cooling'}),
    ('Система жидкостного охлаждения Deepcool SPARTACUS 360', {}, '', {'liquid_cooling'}),
    ('Башенный кулер Acme A500 AM5', {}, '', {'air_cooling'}),
    ('Кулер Acme A500', {'Тип охлаждения': ['Воздушное']}, '', {'air_cooling'}),
    ('Кулер Acme A500', {}, 'Устройство оснащено вентилятором и тепловыми трубками.', {'air_cooling'}),
    ('Кулер Acme A500', {'Совместимый сокет': ['AM5'], 'Вентилятор': ['120x120мм']}, '', set()),
    ('Кулер Acme A500', {}, 'Другая модель оснащена вентилятором и тепловыми трубками.', set()),
    ('Кулер Acme A500', {}, 'Кулер оснащен медными теплотрубками. В комплект входит вентилятор.', {'air_cooling'}),
    ('Кулер Acme A500', {}, 'Устройство является альтернативой жидкостному охлаждению.', set()),
    ('Кулер Acme A500', {}, 'Устройство описывает воздушное охлаждение и водяное охлаждение.', set()),
    ('Термопаста Acme для систем водяного охлаждения', {}, '', set()),
    ('Водяное охлаждение Acme A500', {}, 'Устройство оснащено вентилятором и тепловыми трубками.', {'liquid_cooling'}),
    ('Кулер Acme A500 без жидкостного охлаждения', {}, '', set()),
])
def test_cooler_capability_requires_evidence_of_the_cooling_method(title, attributes, description, expected):
    facts = extract_offer_facts(title, 'Acme', attributes, description)
    assert facts.capabilities == frozenset(expected)


def test_missing_inputs_return_immutable_empty_facts():
    facts = extract_offer_facts(None, None, None, None)
    assert (facts.identity, facts.purpose, facts.interfaces, facts.compatibility) == ('', (), frozenset(), frozenset())
    with pytest.raises(FrozenInstanceError):
        facts.identity = 'changed'


def test_usb_device_title_proves_only_the_generic_own_interface():
    facts = extract_offer_facts("USB-концентратор Buro BU-HUB4-U2.0", "Buro", {}, None)
    assert facts.interfaces == {"usb"}
    assert not facts.input_interfaces and not facts.output_interfaces
    assert not extract_offer_facts("Подставка для USB-концентратора", "", {}, None).interfaces
