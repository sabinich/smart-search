from decimal import Decimal

import pytest

from searchapp.offer_metadata import extract_offer_metadata
from searchapp.structured_facets import Condition, catalog_values, eligible_values


def test_native_pixels_from_catalog_specification_feed_uses_the_same_key():
    values = extract_offer_metadata(
        'Монитор Acme M34', {}, '34" LCD TFT LED, 3440 × 1440, черный', category='Мониторы',
    )
    assert values.values == {'screen_pixels': ('3440x1440',)}
    assert eligible_values(values.values, [Condition('screen_pixels', 'eq', '3440x1440')])
    proof, = values.provenance['screen_pixels']
    assert (proof.value, proof.source) == ('3440x1440', 'description')
    assert '3440' in proof.excerpt


def test_typed_feed_authority_blocks_conflicting_text_and_matrix_families():
    attrs = {'Разрешение экрана': ['FullHD'], 'Тип матрицы': ['TFT VA']}
    typed = catalog_values(attrs)
    found = extract_offer_metadata(
        'Монитор Acme M34, IPS, 3440x1440', attrs, 'Родное разрешение: 3440 × 1440.', typed_values=typed,
    )
    assert found.values == typed == {'screen_pixels': ('1920x1080',)}
    assert 'display:ips' not in found.capabilities
    assert found.provenance == {}


def test_absent_feed_value_allows_recovery_of_explicit_panel_type():
    found = extract_offer_metadata('Монитор Acme 27 QHD IPS', {'Тип матрицы': ['не указано']}, '')
    assert found.values['screen_pixels'] == ('2560x1440',)
    assert found.capabilities == frozenset({'display:ips'})
    assert found.provenance['display:ips'][0].source == 'title'


@pytest.mark.parametrize(('title', 'category', 'description'), [
    ('Кронштейн Acme', 'Кронштейны', 'Для мониторов с матрицей IPS, 3840×2160.'),
    ('Док-станция Acme', '', 'Устройство поддерживает вывод на внешний экран 3840×2160.'),
    ('Монитор Acme', '', 'По сравнению с другой моделью, разрешение экрана 3840×2160.'),
    ('Монитор Acme', '', 'Совместимый источник: 3840×2160; родное разрешение: 1920×1080.'),
    ('Монитор Acme', '', 'Разрешение входного сигнала: 3840×2160. Габариты: 1200×800 мм.'),
    ('Монитор Acme IPS-Level', '', ''),
    ('Монитор Acme не IPS', '', 'Не поддерживается разрешение 3840×2160.'),
    ('Монитор Acme 1920x1080', '', 'Родное разрешение: 2560 × 1440.'),
])
def test_comparison_input_dimensions_negation_alias_claims_and_conflicts_abstain(title, category, description):
    found = extract_offer_metadata(title, {}, description, category=category)
    assert 'screen_pixels' not in found.values
    assert found.capabilities == frozenset()


def test_disk_form_and_thickness_are_owned_and_independently_typed():
    found = extract_offer_metadata('Внутренний SSD Acme 2,5" SATA', {}, 'SSD • 2.5in • толщина 7 мм • 500 ГБ')
    assert found.values == {'format:disk25': ('yes',), 'disk_height_mm': (Decimal('7'),)}
    assert {p.source for p in found.provenance['format:disk25']} == {'title', 'description'}
    assert found.provenance['disk_height_mm'][0].source == 'description'


def test_disk_forms_abstain_for_adapters_and_respect_disagreement_with_typed_feed():
    adapter = extract_offer_metadata('Адаптер Acme для SSD M.2 на 2,5"', {}, 'Поддерживает накопители M.2.')
    assert adapter.values == {}
    drive = extract_offer_metadata('SSD Acme 2,5"', {'Форм-фактор': ['3.5in']}, '')
    assert drive.values == {'format:disk35': ('yes',)}
    assert drive.provenance == {}


def test_storage_reviewed_forms_do_not_mix_m2_and_mm_model_tokens():
    found = extract_offer_metadata('Внутренний SSD Acme M.2 2280', {}, 'SSD, 512 ГБ')
    assert found.values == {'format:disk_m2': ('yes',)}
    assert not extract_offer_metadata('Ноутбук Acme, SSD M.2', {}, '').values


def test_camera_video_dimension_differs_from_photo_and_monitor_output():
    found = extract_offer_metadata('Вебкамера Acme', {}, 'Проводное • 2 Мпикс. • 1920×1080', category='Вебкамеры')
    assert found.values == {'video:fullhd': ('yes',)}
    for description in ('Фото: 1920×1080. Видео: 1280×720.', 'Вывод на монитор: 1920×1080.'):
        assert extract_offer_metadata('Вебкамера Acme', {}, description).values == {}


def test_codec_scope_and_exact_standard_are_required():
    phone = extract_offer_metadata('IP-телефон Acme', {}, 'SIP-аккаунты:4, кодеки:G.711a/u, G.722, G.726, форматы:XML')
    assert phone.values['protocol:g722'] == ('yes',)
    recorder = extract_offer_metadata('Видеорегистратор Acme', {}, 'ОС Linux, 16-канальный, H.264, H.265, PCM')
    assert recorder.values['video:h265'] == ('yes',)
    assert extract_offer_metadata('IP-телефон Acme', {}, 'Кодеки: G.722.1, G.711').values == {}
    assert extract_offer_metadata('Видеорегистратор Acme', {}, 'Совместимые камеры поддерживают H.265.').values == {}
    assert extract_offer_metadata('Видеорегистратор Acme', {'Формат сжатия': ['H.264']}, 'Кодеки: H.265').values == {}


def test_ip_digits_are_separate_and_x_is_never_filled():
    found = extract_offer_metadata('Терминал сбора данных Acme', {}, 'Android 10 • IP65 • черный')
    assert found.values == {'ingress_rating': ('ip65',), 'ingress_solid': (Decimal('6'),), 'ingress_water': (Decimal('5'),)}
    unknown = extract_offer_metadata('Терминал сбора данных Acme', {}, 'Степень защиты корпуса: IPX5')
    assert unknown.values == {'ingress_rating': ('ipx5',), 'ingress_water': (Decimal('5'),)}
    assert not extract_offer_metadata('Чехол для терминала с IP67', {}, '').values


def test_real_mount_rotation_does_not_pick_up_tilt_or_pivot_of_monitor():
    found = extract_offer_metadata('Кронштейн Acme', {}, 'до 32", наклон 45...90°, поворот 180°, крепеж 75/100 мм')
    assert found.values == {'screen_angle': (Decimal('180'),)}
    assert not extract_offer_metadata('Кронштейн Acme', {}, 'Поворот экрана подключаемого монитора: 180°.').values
    assert not extract_offer_metadata('Кронштейн Acme', {}, 'Поворот: ±90°.').values


@pytest.mark.parametrize(('title', 'description', 'key', 'value'), [
    ('USB-флеш-накопитель Acme USB 2.0 16GB', '', 'flash_capacity', Decimal(16)),
    ('USB-концентратор Acme', 'Интерфейс: USB 3.2 Gen 1', 'storage:usb3', 'yes'),
    ('Точка доступа Acme AX-Outdoor', '', 'network:outdoor', 'yes'),
    ('Ламинатор Acme A3', '', 'paper_max', 'a3'),
    ('Шредер Acme', 'Уровень секретности P-4 (DIN 66399).', 'shredder_security', 'p-4'),
    ('Резак Acme', 'Сабельный резак Acme со стальной базой.', 'cutter:saber', 'yes'),
    ('Циркулярная пила Acme', '1200 Вт, 5200 об/мин, макс. диаметр диска: 185 мм', 'saw_blade_mm', Decimal(185)),
    ('Кресло Acme', 'Кресло оснащено сетчатой спинкой.', 'chair:mesh_back', 'yes'),
])
def test_reviewed_values_use_role_and_local_specification(title, description, key, value):
    found = extract_offer_metadata(title, {}, description)
    assert found.values[key] == (value,)
    assert found.provenance[key][0].value == value


def test_explicit_negative_or_other_declared_protocol_blocks_recovery():
    found = extract_offer_metadata('USB-концентратор Acme USB 3.2', {'Интерфейс': ['USB 2.0']}, '')
    assert found.values == {'storage:usb2': ('yes',)}
    assert found.provenance == {}
    found = extract_offer_metadata('Точка доступа Acme Outdoor', {'Размещение': ['Внутреннее']}, '')
    assert found.values == {}


def test_offered_values_are_an_overlay_over_the_supplied_typed_values():
    supplied = {'unrelated': (Decimal(11),)}
    found = extract_offer_metadata('Монитор Acme 400 нит', {}, '', typed_values=supplied)
    assert supplied == {'unrelated': (Decimal(11),)}
    assert found.values == {'unrelated': (Decimal(11),), 'luminance': (Decimal(400),)}
    assert set(found.provenance) == {'luminance'}


def test_own_assertion_binds_pixels_and_matrix_but_external_output_does_not():
    found = extract_offer_metadata(
        'Монитор Acme', {}, 'Монитор оснащен IPS-матрицей. Устройство имеет родное разрешение 2560x1440.',
    )
    assert found.values == {'screen_pixels': ('2560x1440',)}
    assert found.capabilities == frozenset({'display:ips'})
    indirect = extract_offer_metadata(
        'Монитор Acme', {}, 'Устройство имеет разрешение 2560x1440 через внешний адаптер.',
    )
    assert not indirect.values


def test_peak_hdr_brightness_is_not_a_nominal_luminance_fact():
    found = extract_offer_metadata('Монитор Acme 1000 нит HDR', {}, 'Пиковая яркость 1000 нит.')
    assert 'luminance' not in found.values


def test_disk_compound_feed_form_has_authoritative_thickness():
    found = extract_offer_metadata('SSD Acme, толщина 9 мм', {'Форм-фактор': ['2.5in 7mm']}, 'Толщина 9 мм.')
    assert found.values == {'format:disk25': ('yes',), 'disk_height_mm': (Decimal(7),)}
    assert found.provenance == {}


def test_supplied_owned_identity_can_prove_a_value_when_raw_title_cannot():
    found = extract_offer_metadata('Кронштейн Acme для монитора', {}, '', identity='Кронштейн Acme поворот 180°')
    assert found.values == {'screen_angle': (Decimal(180),)}
    assert found.provenance['screen_angle'][0].source == 'identity'


def test_accessory_title_keeps_a_shared_category_from_establishing_ownership():
    found = extract_offer_metadata(
        'Модуль расширения Acme для IP-телефона', {}, 'Кодеки: G.722.', category='IP-телефоны',
    )
    assert not found.values


@pytest.mark.parametrize(('description', 'key', 'value'), [
    ('Acme H03 — 4-портовый концентратор USB 3.0, который работает быстрее, чем USB 2.0.', 'storage:usb3', 'yes'),
    ('Входящие1 × USB 3.0, Выходящие5 × USB 3.0USB 3.0, черный', 'storage:usb3', 'yes'),
])
def test_hub_service_generation_in_own_catalog_phrasing(description, key, value):
    found = extract_offer_metadata('USB-концентратор Acme H03', {}, description)
    assert found.values == {key: (value,)}


@pytest.mark.parametrize(('title', 'description', 'key', 'value'), [
    ('Кресло Acme', 'Его конструкция оснащена эргономичной сетчатой спинкой.', 'chair:mesh_back', 'yes'),
    ('Кресло Acme', 'Кресло не имеет подлокотников, но оснащено сетчатой спинкой.', 'chair:mesh_back', 'yes'),
    ('Резак Acme', 'Резак сабельный Acme идеален для дома или малого офиса.', 'cutter:saber', 'yes'),
    ('Ламинатор Acme', 'Устройство поддерживает форматы от А6 до А3, работает с пленкой.', 'paper_max', 'a3'),
    ('Шредер Acme', 'Офисный уничтожитель документов до 5 листов с уровнем секретности P-4 (DIN 66399).',
     'shredder_security', 'p-4'),
    ('Шредер Acme (секр.P-4)', '', 'shredder_security', 'p-4'),
    ('Шредер Acme', 'Перекрестная резка соответствует P-4 уровню секретности по DIN 66399.',
     'shredder_security', 'p-4'),
])
def test_explicit_owned_property_survives_unrelated_marketing_or_negative_clause(title, description, key, value):
    assert extract_offer_metadata(title, {}, description).values[key] == (value,)


@pytest.mark.parametrize(('title', 'description'), [
    ('Монитор Acme 1200 x 800 x 500', ''),
    ('Монитор Acme', 'Габариты: 1200 x 800 x 500 мм.'),
    ('Монитор Acme 550 x 320', ''),
    ('USB-концентратор Acme H03', 'Vendor B05 — 4-портовый концентратор USB 3.0.'),
    ('USB-концентратор Acme H03', 'Это не концентратор USB 3.0.'),
    ('Кресло Acme', 'Другая модель имеет сетчатую спинку. Его конструкция оснащена сетчатой спинкой.'),
])
def test_owned_specification_requires_dimension_kind_or_matching_subject(title, description):
    assert not extract_offer_metadata(title, {}, description).values


def test_typed_ingress_digits_without_a_prefix_override_text():
    found = extract_offer_metadata('Терминал сбора данных Acme IP67', {'Класс защиты IP': ['65']}, '')
    assert found.values['ingress_rating'] == ('ip65',)
    assert found.provenance == {}


@pytest.mark.parametrize(('title', 'key'), [
    ('IP-телефон Acme G722', 'protocol:g722'),
    ('Видеорегистратор Acme H265', 'video:h265'),
])
def test_unpunctuated_codec_like_model_suffix_needs_a_property_label(title, key):
    assert key not in extract_offer_metadata(title, {}, '').values


def test_plotter_keeps_the_paper_format_on_the_owned_sku():
    from searchapp.offer_metadata import extract_offer_metadata

    a1 = extract_offer_metadata("Плоттер Acme CX24", {"Максимальный формат": ["A1"]}, "", category="Плоттеры")
    a0 = extract_offer_metadata("Плоттер Acme CX36", {"Максимальный формат": ["A0"]}, "", category="Плоттеры")
    assert a1.values["paper_max"] == ("a1",)
    assert a0.values["paper_max"] == ("a0",)
