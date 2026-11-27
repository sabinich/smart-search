from decimal import Decimal

from searchapp.structured_facets import catalog_values, eligible_values, incompatible_factory_os, requested_values


def test_luminance_uses_the_number_next_to_its_unit_and_field():
    demand = requested_values("монитор 28 дюймов, яркость от 350 кд/м²")
    assert [(rule.key, rule.op, rule.value) for rule in demand] == [("luminance", "ge", Decimal(350))]
    assert eligible_values(catalog_values({"Яркость": ["400"]}), demand)
    assert not eligible_values(catalog_values({"Яркость": ["280"]}), demand)
    assert not eligible_values(catalog_values({"Мощность": ["400"]}), demand)


def test_maximum_noise_and_exact_number_of_keys_have_separate_ranges():
    noise = requested_values("до 44 дБ включительно, кнопки на передней панели")
    assert eligible_values(catalog_values({"Уровень шума": ["44 дБ"]}), noise)
    assert not eligible_values(catalog_values({"Уровень шума": ["46 дБ"]}), noise)
    keys = requested_values("у мыши не меньше семи кнопок")
    assert [(rule.key, rule.op, rule.value) for rule in keys] == [("mouse_keys", "ge", Decimal(7))]
    assert eligible_values(catalog_values({"Количество клавиш мыши": ["8"]}), keys)
    assert not eligible_values(catalog_values({"Количество клавиш мыши": ["3"]}), keys)


def test_quantities_cannot_be_sourced_from_ambiguous_attribute_values():
    values = catalog_values({"Объем установленного SSD": ["1 ТБ"],
                             "Объем": ["2 × 15 л"],
                             "Число ядер процессора": ["32"]})
    assert values["installed_ssd"] == (Decimal(1000),)
    assert values["cpu_cores"] == (Decimal(32),)
    assert "volume_l" not in values


def test_contradictory_bounds_cannot_be_met_with_different_values():
    required = requested_values("уровень шума не выше 42 дБ, шум больше 50 дБ")
    values = catalog_values({"Уровень шума": ["41 дБ", "55 дБ"]})
    assert len(required) == 2
    assert not eligible_values(values, required)


def test_protocol_is_proven_from_the_relevant_fields():
    required = requested_values("маршрутизатор с ipsec и гигабитными портами локальной сети")
    assert len(required) == 2
    assert eligible_values(catalog_values({"Возможности": ["IPSec"], "Интерфейс LAN": ["Ethernet 10/100/1000"]}), required)
    assert not eligible_values(catalog_values({"Интерфейс WAN": ["Gigabit Ethernet"], "Цвет": ["IPSec"]}), required)


def test_query_alternatives_do_not_silently_become_a_strict_conjunction():
    assert not requested_values("монитор с яркостью 250 или 300 кд/м²")
    assert requested_values("монитор с яркостью 300 кд/м² или больше")[0].op == "ge"


def test_display_resolution_requires_the_specific_native_pixel_matrix():
    rules = requested_values("надо выбрать монитор с родным разрешением 3840 на 2160")
    assert rules
    assert eligible_values(catalog_values({"Разрешение экрана": ["3840x2160"]}), rules)
    assert not eligible_values(catalog_values({"Разрешение экрана": ["2560x1440"]}), rules)


def test_memory_counts_capacity_and_speed_are_not_interchangeable():
    rules = requested_values("Оперативная память DDR5-5600 по 16 ГБ, комплект из двух модулей")
    expected = {"Тип памяти": ["DDR5"], "Частота памяти": ["5600"], "Ёмкость одного модуля": ["16"], "Количество в комплекте": ["2"]}
    assert {rule.key for rule in rules} == {"memory:ddr5", "memory_mhz", "module_gb", "kit_count"}
    assert eligible_values(catalog_values(expected), rules)
    assert not eligible_values(catalog_values({**expected, "Количество в комплекте": ["1"]}), rules)


def test_raid_requires_vendor_support_in_documented_field():
    required = requested_values("NAS с RAID 6, нужно минимум четыре отсека")
    assert {"raid:6", "bay_count"} == {x.key for x in required}
    assert eligible_values(catalog_values({"RAID": ["0, 1, 5, 6, 10"], "Количество отсеков": ["6"]}), required)
    assert not eligible_values(catalog_values({"RAID": ["0, 1, 5, 10"], "Количество отсеков": ["6"]}), required)


def test_factory_os_contradiction_is_distinct_from_a_real_choice():
    assert incompatible_factory_os("Ноутбук должен быть без ОС. Он должен загрузить предустановленную Windows.")
    assert not incompatible_factory_os("Ноутбук либо без ОС, либо с предустановленной Windows.")
