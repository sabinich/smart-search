import pytest

from searchapp import narrative_facets
from searchapp.narrative_facets import parse_narrative_constraints as parse
from searchapp.structured_facets import requested_values


SSD = "Внутренние твердотельные накопители (SSD)"
HDD = "Жесткие диски"
NAS = "Сетевые хранилища (NAS)"
UPS = "ИБП (Источники бесперебойного питания)"
SCALES = "Весы складские"
RAM = "Оперативная память"
MONITORS = "Мониторы"
PHONES = "IP-телефоны"
TERMINALS = "Терминалы сбора данных"
BOARDS = "Материнские платы"
SWITCHES = "Коммутаторы"
STRIPS = "Сетевые фильтры и стабилизаторы"
HEADSETS = "Наушники и микрофоны"
PRINTERS = "Принтеры и МФУ"


def test_ssd_requires_both_capacity_and_interface_on_the_same_offer():
    plan = parse("Подберите внутренний SSD для рабочих машин. Нужны 480 ГБ и Serial ATA III.")
    assert plan and SSD in plan.category_names
    offers = [
        {"Ёмкость диска": ["480 GB"], "Интерфейс": ["SATA3"]},
        {"Ёмкость диска": ["480 GB"], "Интерфейс": ["PCI Express"]},
        {"Ёмкость диска": ["500 GB"], "Интерфейс": ["SATA3"]},
        {"Ёмкость аккумулятора": ["480 GB"], "Интерфейс": ["SATA3"]},
    ]
    assert [plan.matches(attrs, category_name=SSD) for attrs in offers] == [True, False, False, False]
    assert not plan.matches(offers[0], category_name=HDD)


def test_capacity_units_and_inclusive_and_exclusive_bounds():
    plan = parse("Нужен жёсткий диск с SATA-III, от 2 ТБ и меньше 4 терабайт.")
    for capacity, expected in [("1 TB", False), ("2000 GB", True), ("3.5 TB", True), ("4000 GB", False)]:
        assert plan.matches({"Емкость накопителя": [capacity], "Интерфейс подключения": ["SATA III"]},
                            category_name=HDD) is expected


def test_sata_generation_has_to_be_proven():
    plan = parse("Внутренний SSD 500 ГБ с SATA 6 Гбит/с")
    assert not plan.matches({"Ёмкость диска": ["500 GB"], "Интерфейс": ["SATA"]}, category_name=SSD)
    assert plan.matches({"Ёмкость диска": ["500 GB"], "Интерфейс": ["SATA-III"]}, category_name=SSD)


def test_size_after_sata_is_not_an_interface_generation():
    plan = parse("Жесткий диск SATA 2 ТБ.")
    assert plan.matches({"Ёмкость диска": ["2000 GB"], "Интерфейс": ["SATA3"]}, category_name=HDD)
    assert not plan.matches({"Ёмкость диска": ["4000 GB"], "Интерфейс": ["SATA3"]}, category_name=HDD)


def test_storage_capacity_unit_is_distinct_from_transfer_rate():
    assert parse("SSD со скоростью чтения не ниже 2 GB/s.") is None
    assert parse("ИБП с энергопотреблением 0,6 кВт·ч.") is None


def test_ups_active_power_does_not_use_apparent_power_or_default_to_minimum():
    plan = parse("Нужен линейно-интерактивный ИБП строго на 600 Вт.")
    attrs = {"Тип ИБП": ["Интерактивный (line-interactive)"], "Выходная мощность": ["1000"]}
    assert plan.matches({**attrs, "Эффективная мощность": ["0,6"]}, category_name=UPS,
                        attribute_units={"Эффективная мощность": ["кВт"], "Выходная мощность": ["В·А"]})
    assert not plan.matches({**attrs, "Эффективная мощность": ["650"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Выходная мощность": ["600"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Эффективная мощность": ["600 VA"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Эффективная мощность": ["600"], "Тип ИБП": ["Резервный"]},
                            category_name=UPS)


def test_ups_can_require_both_active_and_apparent_power():
    plan = parse("ИБП не менее 700 Вт, но не больше 1.2 кВА, двойное преобразование")
    attrs = {"Тип ИБП": ["С двойным преобразованием (online)"], "Эффективная мощность": ["700"]}
    assert plan.matches({**attrs, "Выходная мощность": ["1200"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Выходная мощность": ["1300"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Выходная мощность": ["650"]}, category_name=UPS)


def test_shared_watt_unit_applies_to_both_explicit_bounds():
    plan = parse("Интерактивный ИБП мощностью не менее 600 и не более 750 Вт.")
    attrs = {"Тип ИБП": ["Интерактивный"]}
    assert plan.matches({**attrs, "Эффективная мощность": ["600"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Эффективная мощность": ["500"]}, category_name=UPS)


def test_slash_in_a_dual_watt_va_rating_keeps_both_requirements():
    plan = parse("Подберите ИБП 1000 VA/600 W с двойным преобразованием.")
    attrs = {"Тип ИБП": ["С двойным преобразованием"], "Выходная мощность": ["1000"]}
    assert plan.matches({**attrs, "Эффективная мощность": ["600"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Эффективная мощность": ["650"]}, category_name=UPS)


def test_quantity_alternatives_share_units_and_keep_other_constraints():
    plan = parse('Монитор с экраном 24 или 27" и панелью IPS либо VA.')
    for size, panel, expected in [
        ("24", "TFT IPS", True), ("27", "TFT VA", True), ("23.8", "TFT IPS", False), ("27", "TFT TN", False)
    ]:
        assert plan.matches({"Диагональ": [size], "Тип матрицы": [panel]}, category_name=MONITORS) is expected


def test_inclusive_range_requires_a_single_consistent_measurement():
    plan = parse("Мониторы IPS с диагональю от 23,8 до 27 дюймов.")
    panel = {"Тип матрицы": ["Fast IPS"]}
    assert plan.matches({**panel, "Диагональ": ["23.8"]}, category_name=MONITORS)
    assert plan.matches({**panel, "Диагональ": ["27"]}, category_name=MONITORS)
    assert not plan.matches({**panel, "Диагональ": ["21.5", "32"]}, category_name=MONITORS)
    assert not plan.matches({**panel, "Диагональ": ["27 cm"]}, category_name=MONITORS)


def test_same_dimension_alternatives_do_not_flatten_against_a_bound():
    plan = parse("Монитор 24/27 дюймов, диагональ от 25 дюймов, панель VA.")
    panel = {"Тип матрицы": ["TFT VA"]}
    assert plan.matches({**panel, "Диагональ": ["27"]}, category_name=MONITORS)
    assert not plan.matches({**panel, "Диагональ": ["24"]}, category_name=MONITORS)


def test_dashed_range_and_repeated_panel_name():
    plan = parse("Мониторы 23,8–27 дюймов с IPS или матрицей VA.")
    assert plan.matches({"Диагональ": ["25"], "Тип матрицы": ["TFT VA"]}, category_name=MONITORS)
    assert not plan.matches({"Диагональ": ["32"], "Тип матрицы": ["TFT IPS"]}, category_name=MONITORS)


def test_alternative_in_another_dimension_fails_closed():
    plan = parse("Нужен монитор 27 дюймов или IPS.")
    assert plan
    assert not plan.matches({"Диагональ": ["27"], "Тип матрицы": ["TFT IPS"]}, category_name=MONITORS)


def test_explicit_lack_of_ips_needs_known_panel_type():
    plan = parse("Монитор 27 дюймов, без IPS.")
    assert plan.matches({"Диагональ": ["27"], "Тип матрицы": ["TFT VA"]}, category_name=MONITORS)
    assert not plan.matches({"Диагональ": ["27"], "Тип экрана": ["LCD TFT LED"]}, category_name=MONITORS)
    assert not plan.matches({"Диагональ": ["27"], "Тип матрицы": ["TFT IPS"]}, category_name=MONITORS)


def test_scale_limit_and_tare_are_distinct_from_product_weight_and_minimum_load():
    plan = parse("На склад нужны весы с пределом взвешивания ровно 15 кг и вычитанием веса тары.")
    attrs = {"Режимы работы": ["Простое взвешивание", "Учет веса тары"]}
    assert plan.matches({**attrs, "Макс.вес": ["15000"]}, category_name=SCALES,
                        attribute_units={"Макс.вес": ["г"]})
    assert not plan.matches({**attrs, "Вес нетто": ["15"], "Мин.вес": ["15"]}, category_name=SCALES)
    assert not plan.matches({"Макс.вес": ["15"], "Описание": ["Учет веса тары"]}, category_name=SCALES)
    assert not plan.matches({**attrs, "Макс.вес": ["32"]}, category_name=SCALES)


def test_scale_minimum_and_maximum_are_bound_independently():
    plan = parse("Складские весы, минимальный вес до 40 г, максимальный вес не менее 15 кг.")
    assert plan.matches({"Мин.вес": ["30"], "Макс.вес": ["20"]}, category_name=SCALES)
    assert not plan.matches({"Мин.вес": ["50"], "Макс.вес": ["20"]}, category_name=SCALES)
    assert not plan.matches({"Мин.вес": ["30"], "Макс.вес": ["10"]}, category_name=SCALES)


def test_nas_bay_count_and_raid_are_same_offer_even_with_an_alternative():
    plan = parse("Есть сетевое хранилище с четырьмя отсеками под HDD, RAID 5 или RAID 6?")
    assert plan.matches({"Кол-во отсеков": ["4"], "Поддержка RAID": ["1", "6"]}, category_name=NAS)
    assert not plan.matches({"Кол-во отсеков": ["6"], "Поддержка RAID": ["5"]}, category_name=NAS)
    assert not plan.matches({"Количество отсеков": ["4"], "Поддержка RAID": ["50"]}, category_name=NAS)
    assert not plan.matches({"Количество отсеков": ["4"]}, category_name=NAS)


def test_known_category_can_bind_a_model_requirement_and_keep_rejected_variant_out():
    query = "Выбрали модель DS223, нужны четыре диска. Версия с двумя отсеками не подходит."
    assert parse(query) is None
    plan = parse(query, category_name=NAS)
    assert plan.matches({"Количество отсеков": ["4"]}, category_name=NAS)
    assert not plan.matches({"Количество отсеков": ["2"]}, category_name=NAS)
    assert not plan.matches({}, category_name=NAS)


def test_multivalued_capability_exclusion_needs_explicit_negative_evidence():
    plan = parse("NAS на 4 диска, без RAID 5.")
    assert not plan.matches({"Количество отсеков": ["4"], "Поддержка RAID": ["1", "6"]}, category_name=NAS)
    assert plan.matches({"Количество отсеков": ["4"], "Поддержка RAID": ["Нет RAID 5", "6"]}, category_name=NAS)
    assert not plan.matches({"Количество отсеков": ["4"], "Поддержка RAID": ["Нет RAID 5", "5"]}, category_name=NAS)


def test_ram_frequency_supports_ddr_speed_notation_and_owned_title_fallback():
    plan = parse("Сравним модули памяти DDR4-2666. Есть несколько моделей?")
    assert plan.matches({}, category_name=RAM, title="Оперативная память Netac DDR4 2666MHz 1x16GB")
    assert not plan.matches({}, category_name=RAM, title="Оперативная память 16GB SKU-DDR4-2666X")
    assert not plan.matches({"Тип памяти": ["DDR5"]}, category_name=RAM, title="Память DDR4 2666MHz")
    assert not plan.matches({"Тип памяти": ["DDR4"], "Частота памяти": ["не указана"]}, category_name=RAM,
                            title="Память DDR4 2666MHz")


def test_title_fallback_understands_ddr_rating_but_rejects_opaque_identifiers():
    plan = parse("Нужна оперативка DDR4 на 2666 МГц.")
    assert plan.matches({}, category_name=RAM, title="Оперативная память Netac DDR4-2666")
    assert not plan.matches({}, category_name=RAM, title="Оперативная память Netac SKU-DDR4-2666")
    assert not plan.matches({"Частота памяти": ["2666"]}, category_name=RAM,
                            title="Оперативная память Netac SKU-DDR4")
    panel = parse("Монитор 27 дюймов IPS.")
    assert not panel.matches({}, category_name=MONITORS, title="Монитор 27-inch SKU-IPS")


def test_module_capacity_and_frequency_are_independent():
    plan = parse("Оперативная память DDR4, планка 16 ГБ и от 2,666 ГГц.")
    attrs = {"Частота памяти": ["2666 MT/s"], "Тип памяти": ["DDR4"]}
    assert plan.matches({**attrs, "Ёмкость одного модуля": ["16"]}, category_name=RAM)
    assert not plan.matches({**attrs, "Ёмкость одного модуля": ["8"], "Количество в комплекте": ["2"]},
                            category_name=RAM)


def test_memory_sticks_are_a_typed_request_with_generation_shorthand():
    plan = parse("Нужна планка DDR4/5 от 4800 МГц.")
    assert plan.matches({"Тип памяти": ["DDR5"], "Частота памяти": ["4800"]}, category_name=RAM)
    assert not plan.matches({"Тип памяти": ["DDR3"], "Частота памяти": ["5600"]}, category_name=RAM)


def test_sip_count_and_xml_provisioning_need_their_own_fields():
    plan = parse("Подберите IP-телефоны, хотя бы четыре линии SIP, конфигурация в XML.")
    attrs = {"К-воSIP-аккаунтов": ["4"], "Форматы настроек": ["BLF", "XML"], "Тип устройства": ["IP-телефон"]}
    assert plan.matches(attrs, category_name=PHONES)
    assert not plan.matches({**attrs, "Форматы настроек": ["BLF"]}, category_name=PHONES, title="Телефон XML")
    assert not plan.matches({**attrs, "К-воSIP-аккаунтов": ["2"]}, category_name=PHONES)
    assert not plan.matches({**attrs, "Тип устройства": ["Базовый блок"]}, category_name=PHONES)
    assert not plan.matches(attrs, category_name="Телефоны DECT")


def test_explicit_negative_in_a_combined_feed_field_does_not_prove_support():
    plan = parse("IP-телефоны на 4 SIP-аккаунта с настройками XML.")
    attrs = {"К-воSIP-аккаунтов": ["4"], "Форматы настроек": ["BLF, XML не поддерживается"]}
    assert not plan.matches(attrs, category_name=PHONES)
    assert not plan.matches({**attrs, "Форматы настроек": ["BLF, без XML"]}, category_name=PHONES)


@pytest.mark.parametrize("rating_choices", ["IP 65 либо IP67", "IP65/IP67", "IP65/67"])
def test_terminal_protection_or_stays_conjoined_with_android_version(rating_choices):
    plan = parse(f"Для склада подберите ТСД с Android 13. Подходит класс защиты {rating_choices}.")
    for os, rating, expected in [
        ("Android 13", "IP65", True), ("Android 13", "IP67", True), ("Android 12", "IP67", False),
        ("Android 13", "IP66", False), ("Android 13", "Нет IP67", False)
    ]:
        assert plan.matches({"Операционная система": [os], "Класс защиты IP": [rating]},
                            category_name=TERMINALS) is expected


def test_ingress_rating_threshold_checks_both_components():
    plan = parse("ТСД, Android не ниже 13, защита не ниже IP65.")
    assert plan.matches({"Операционная система": ["Android 14"], "Класс защиты IP": ["IP67"]},
                        category_name=TERMINALS)
    assert not plan.matches({"Операционная система": ["Android 14"], "Класс защиты IP": ["IPX7"]},
                            category_name=TERMINALS)


def test_scanner_type_uses_offer_role_for_shared_category():
    query = "Для кассы нужны стационарные сканеры Data Matrix. Прайс-чекеры не подходят."
    plan = parse(query)
    attrs = {"Вид сканера": ["Стационарный"], "Поддерживаемые штрих-коды": ["QR-код", "DataMatrix"]}
    category = "Сканеры штрихкодов"
    assert plan.matches(attrs, category_name=category, title="Сканер штрих-кодов Test")
    assert not plan.matches(attrs, category_name=category, title="Прайс-чекер Test")
    assert not plan.matches(attrs, category_name=category)


def test_recording_channel_count_and_codec_never_use_camera_specs():
    plan = parse("Видеорегистратор минимум на восемь каналов с H.265.")
    attrs = {"Кол-во каналов": ["8"], "Формат сжатия": ["H264", "H.265"]}
    assert plan.matches(attrs, category_name="Видеорегистраторы")
    assert not plan.matches(attrs, category_name="IP-видеокамеры")


def test_power_supply_certification_uses_power_supplies_only():
    plan = parse("Блок питания 750W с сертификатом 80+ Gold.")
    attrs = {"Мощность": ["750"], "Сертификаты": ["ATX12V 3.0", "80 PLUS Gold"]}
    assert plan.matches(attrs, category_name="Блоки питания")
    assert not plan.matches(attrs, category_name=UPS)
    assert not plan.matches({**attrs, "Сертификаты": ["80 PLUS Bronze"]}, category_name="Блоки питания")


def test_notebook_net_weight_requirement_uses_mass_not_screen_size():
    plan = parse('Ищу ноутбук 14" не тяжелее 1800 г.')
    attrs = {"Диагональ экрана": ["14"], "Вес брутто": ["1.6"]}
    assert plan.matches({**attrs, "Вес нетто": ["1.8 kg"]}, category_name="Ноутбуки")
    assert plan.matches({**attrs, "Вес нетто": ["1.7 kg"]}, category_name="Ноутбуки")
    assert not plan.matches({**attrs, "Вес нетто": ["2 kg"]}, category_name="Ноутбуки")
    assert not plan.matches(attrs, category_name="Ноутбуки")


def test_human_labels_present_requested_values_in_catalog_units():
    plan = parse("ТСД с Android 13 и IP65/IP67.")
    assert plan.labels == ("Операционная система = Android 13", "Класс защиты IP = IP65 или IP67")
    assert plan.label == "Операционная система = Android 13, Класс защиты IP = IP65 или IP67"
    assert "≥ 600 Вт" in parse("ИБП не менее 0.6 кВт.").label


def test_remaining_query_removes_diagonal_and_panel_but_preserves_hdmi():
    plan = parse("Монитор 27 дюймов VA с HDMI.")
    assert plan.remaining_query == "монитор" + " " * len(" 27 дюймов VA ") + "с hdmi."


def test_remaining_query_preserves_independent_fact_after_a_consumed_disjunction():
    plan = parse("Монитор 24 или 27 дюймов, IPS, разрешение 2560x1440.")
    assert plan.remaining_query.startswith("монитор ")
    assert "или" not in plan.remaining_query
    assert "27" not in plan.remaining_query
    assert "ips" not in plan.remaining_query
    assert [(condition.key, condition.value) for condition in requested_values(plan.remaining_query)] == [
        ("screen_pixels", "2560x1440"),
    ]


def test_remaining_query_preserves_unconsumed_source_across_shorthand_rewrites():
    query = "Монитор 23.8–27 дюймов, без IPS либо TN. DisplayPort 1.2–1.4, до 25000 ₽."
    plan = parse(query)
    assert "displayport 1.2-1.4, до 25000 ₽." in plan.remaining_query
    assert "без" not in plan.remaining_query
    assert "либо" not in plan.remaining_query
    assert "23.8" not in plan.remaining_query

    terminal = parse("ТСД Android 13, IP65/67 и QR.")
    assert "ip65" not in terminal.remaining_query
    assert "/67" not in terminal.remaining_query
    assert terminal.remaining_query.endswith("и qr.")


@pytest.mark.parametrize("query", [
    "Нужен 480 ГБ SATA III",
    "Покажите складские весы для упаковки",
    "Нужен кабель для монитора 27 дюймов IPS",
    "Ищем батарею для ИБП 600 Вт, линейно-интерактивный",
    "ПО для IP-телефонии, настройки XML",
    "Выбираем NAS или внутренние SSD на 4 ТБ",
    "Нужна сумка для игрового ноутбука 16 дюймов и IPS",
    "В накладной Eaton Online 9E1000I. Покажите этот ИБП.",
])
def test_type_gate_prevents_unowned_or_unbound_facets(query):
    assert parse(query) is None


def test_bare_monitor_diagonal_panel_and_unmarked_ports_are_one_offer_requirements():
    plan = parse("Подберите монитор 27 IPS, нужны USB-C и сетевой RJ-45.")
    attrs = {"Диагональ": ["27"], "Тип матрицы": ["TFT IPS"],
             "Интерфейсы": ["Type-C", "Gigabit Ethernet RJ45"]}
    assert plan.matches(attrs, category_name=MONITORS)
    assert not plan.matches({**attrs, "Диагональ": ["23.8"]}, category_name=MONITORS)
    assert not plan.matches({**attrs, "Интерфейсы": ["USB Type-C", "Gigabit Ethernet"]}, category_name=MONITORS)
    assert not plan.matches({**attrs, "Интерфейсы": ["RJ-45"]}, category_name=MONITORS)
    assert not plan.matches({**attrs, "Тип матрицы": ["TFT VA"]}, category_name=MONITORS)


def test_network_rj45_distinguishes_ethernet_from_unqualified_or_mini_jacks():
    plan = parse("Монитор 27 IPS с сетевым портом RJ45 и Type-C.")
    attrs = {"Диагональ": ["27"], "Тип матрицы": ["TFT IPS"]}
    assert plan.matches({**attrs, "Интерфейсы": ["Type-C", "2.5G Ethernet RJ45"]}, category_name=MONITORS)
    for port in ("RJ45", "Mini RJ45"):
        assert not plan.matches({**attrs, "Интерфейсы": ["Type-C", port]}, category_name=MONITORS)


def test_bare_va_monitor_diagonal_keeps_an_explicit_complementary_hdmi_demand():
    from searchapp.offer_retrieval import offer_demand

    plan = parse("Монитор VA 27 с HDMI.")
    assert plan.matches({"Диагональ": ["27"], "Тип матрицы": ["TFT VA"]}, category_name=MONITORS)
    assert not plan.matches({"Диагональ": ["24"], "Тип матрицы": ["TFT VA"]}, category_name=MONITORS)
    assert "27" not in plan.remaining_query
    assert offer_demand(plan.remaining_query).interfaces == frozenset({"hdmi"})


def test_bare_monitor_diagonal_does_not_consume_refresh_or_model_numbers():
    plan = parse("Монитор 27 IPS, частота 60 Гц.")
    assert plan.matches({"Диагональ": ["27"], "Тип матрицы": ["TFT IPS"]}, category_name=MONITORS)
    assert "60 гц" in plan.remaining_query
    model = parse("Монитор P2725HE IPS.")
    assert "p2725he" in model.remaining_query
    assert all(rule.key != "diagonal" for clause in model.conditions for rule in clause)


def test_motherboard_requires_socket_and_memory_generation_from_owned_fields():
    plan = parse("Ищу материнскую плату под LGA-1700 с DDR4.")
    attrs = {"Сокет": ["LGA 1700"], "Тип памяти": ["DDR4"]}
    assert plan.matches(attrs, category_name=BOARDS)
    assert not plan.matches({**attrs, "Тип памяти": ["DDR5"]}, category_name=BOARDS)
    assert not plan.matches({"Совместимые процессоры": ["LGA1700"], "Тип памяти": ["DDR4"]}, category_name=BOARDS)
    assert not plan.matches({**attrs, "Warning": ["Сокет указан неверно"]}, category_name=BOARDS)
    assert not plan.matches(attrs, category_name=RAM)


def test_incompatible_socket_and_ddr_cannot_be_proved_by_a_bad_listing():
    plan = parse("Нужна материнка с АМ5 и поддержкой планок DDR4.")
    assert not plan.matches({"Сокет": ["Socket AM5"], "Тип памяти": ["DDR5"]}, category_name=BOARDS)
    assert not plan.matches({"Сокет": ["Socket AM4"], "Тип памяти": ["DDR4"]}, category_name=BOARDS)
    assert not plan.matches({"Сокет": ["Socket AM5"], "Тип памяти": ["DDR4"]}, category_name=BOARDS)


def test_switch_requires_802_3bt_delivery_and_the_exact_physical_uplink():
    plan = parse("Свитч с аплинком SFP+ и питанием по IEEE 802.3bt.")
    assert plan.labels == ("Интерфейс uplink = SFP+", "Стандарт PoE = IEEE 802.3bt")
    attrs = {"ПредоставлениеPoE": ["PoE (IEEE 802.3bt)"], "Интерфейсы Uplink": ["SFP+"]}
    assert plan.matches(attrs, category_name=SWITCHES)
    assert not plan.matches({**attrs, "ПредоставлениеPoE": ["PoE Plus (IEEE 802.3at)"]}, category_name=SWITCHES)
    assert not plan.matches({**attrs, "Интерфейсы Uplink": ["SFP", "QSFP+"]}, category_name=SWITCHES)
    assert not plan.matches({"ПредоставлениеPoE": ["PoE (IEEE 802.3bt)"], "Совместимые модули": ["SFP+"]},
                            category_name=SWITCHES)
    assert not plan.matches({"Стандарты связи": ["IEEE 802.3bt"], "Интерфейсы Uplink": ["SFP+"]},
                            category_name=SWITCHES)


def test_switch_keeps_a_module_compatibility_request_separate_from_uplink():
    plan = parse("Коммутатор с PoE++, аплинк SFP, совместим с модулем SFP+.")
    attrs = {"Предоставление PoE": ["IEEE 802.3bt"], "Интерфейс Uplink": ["SFP"]}
    assert plan.matches(attrs, category_name=SWITCHES)
    assert not plan.matches({**attrs, "Интерфейс Uplink": ["SFP+"]}, category_name=SWITCHES)
    assert "совместим с модулем sfp+" in plan.remaining_query


def test_surge_protector_ac_sockets_and_usb_count_are_independent():
    plan = parse("Нужен сетевой фильтр с шестью гнёздами и двумя USB-портами.")
    attrs = {"Тип стабилизатора": ["Сетевой фильтр"], "Количество розеток": ["6"],
             "Количество USB-портов": ["2"]}
    assert plan.matches(attrs, category_name=STRIPS)
    assert not plan.matches({**attrs, "Количество розеток": ["4"]}, category_name=STRIPS)
    assert not plan.matches({**attrs, "Количество USB-портов": ["3"]}, category_name=STRIPS)
    assert not plan.matches({**attrs, "Тип стабилизатора": ["Стабилизатор напряжения"]}, category_name=STRIPS)
    assert not plan.matches({k: v for k, v in attrs.items() if k != "Количество USB-портов"},
                            category_name=STRIPS, title="Сетевой фильтр Test USB")


def test_power_extension_usb_presence_still_needs_owned_evidence():
    plan = parse("Сетевой удлинитель на 4 розетки с USB для зарядки.")
    attrs = {"Тип стабилизатора": ["Сетевой удлинитель"], "Количество розеток": ["4"]}
    assert plan.matches({**attrs, "Количество USB-портов": ["3"]}, category_name=STRIPS)
    assert not plan.matches(attrs, category_name=STRIPS)


def test_exact_type_f_ups_outlet_count_rejects_mixed_or_input_only_evidence():
    plan = parse("Нужен упс ровно на две розетки Schuko, тип F.")
    attrs = {"Количество выходов": ["2"], "Выходной разъем": ["розетка CEE 7/4 Shuko"]}
    assert plan.matches(attrs, category_name=UPS)
    assert not plan.matches({**attrs, "Количество выходов": ["4"]}, category_name=UPS)
    assert not plan.matches({**attrs, "Выходной разъем": ["розетка CEE 7/4 Shuko", "IEC 60320 C13"]},
                            category_name=UPS)
    assert not plan.matches({**attrs, "Выходной разъем": ["розетка CEE 7/7 Shuko France"]}, category_name=UPS)
    assert not plan.matches({"Количество выходов": ["2"], "Вход питания": ["вилка CEE 7/4 Schuko"]},
                            category_name=UPS)


def test_ups_can_request_a_total_count_and_schuko_presence_independently():
    plan = parse("ИБП с четырьмя выходами, в том числе Schuko.")
    assert plan.matches({"Количество выходов": ["4"], "Выходные разъемы": ["CEE 7/3", "IEC 60320 C13"]},
                        category_name=UPS)


def test_registered_ecc_module_capacity_needs_all_three_proof_fields():
    plan = parse("Серверная оперативная память 64 ГБ, RDIMM ECC.")
    attrs = {"Буферизация": ["Registered"], "Контроль ошибок": ["ECC"], "Ёмкость одного модуля": ["64"]}
    assert plan.matches(attrs, category_name=RAM)
    assert not plan.matches({**attrs, "Буферизация": ["Unbuffered"]}, category_name=RAM)
    assert not plan.matches({**attrs, "Контроль ошибок": ["On-Die ECC"]}, category_name=RAM)
    assert not plan.matches({**attrs, "Контроль ошибок": ["non-ECC"]}, category_name=RAM)
    assert not plan.matches({**attrs, "Ёмкость одного модуля": ["32"], "Количество в комплекте": ["2"]},
                            category_name=RAM)
    assert not plan.matches({"Форм-фактор": ["DIMM 288-pin"], "Контроль ошибок": ["ECC"],
                             "Ёмкость одного модуля": ["64"]}, category_name=RAM)


def test_single_ear_wired_headset_needs_its_connector():
    plan = parse("Для звонков нужна проводная гарнитура на одно ухо под USB-A.")
    attrs = {"Тип": ["Гарнитура с 1 наушником"], "Подключение": ["Проводное"],
             "Интерфейс подключения": ["USB 2.0 Type-A"]}
    assert plan.matches(attrs, category_name=HEADSETS)
    assert not plan.matches({**attrs, "Тип": ["Гарнитура с двумя наушниками"]}, category_name=HEADSETS)
    assert not plan.matches({**attrs, "Тип": ["Микрофон"]}, category_name=HEADSETS)
    assert not plan.matches({**attrs, "Подключение": ["Беспроводное"]}, category_name=HEADSETS)
    assert not plan.matches({**attrs, "Интерфейс подключения": ["Type-C"]}, category_name=HEADSETS)
    assert not plan.matches({k: v for k, v in attrs.items() if k != "Интерфейс подключения"},
                            category_name=HEADSETS, title="Гарнитура Mono USB-C/A")


def test_monochrome_laser_mfp_proves_fax_and_gigabit_ethernet_separately():
    plan = parse("Подберите ч/б лазерное МФУ с факсом и гигабитной локальной сетью.")
    attrs = {"Тип устройства": ["МФУ"], "Печать": ["Черно-белая"], "Тип принтера": ["Лазерный"],
             "Состав МФУ": ["Печать", "Сканирование", "Факс"],
             "Интерфейс подключения": ["USB 2.0", "Gigabit Ethernet"]}
    assert plan.matches(attrs, category_name=PRINTERS)
    assert not plan.matches({**attrs, "Тип устройства": ["Принтер"]}, category_name=PRINTERS)
    assert not plan.matches({**attrs, "Печать": ["Цветная"]}, category_name=PRINTERS)
    assert not plan.matches({**attrs, "Тип принтера": ["Струйный"]}, category_name=PRINTERS)
    assert not plan.matches({**attrs, "Состав МФУ": ["Факс (опционально)"]}, category_name=PRINTERS)
    assert not plan.matches({**attrs, "Состав МФУ": ["Сканирование"],
                             "Интерфейс подключения": ["телефонная линия", "Gigabit Ethernet"]},
                            category_name=PRINTERS)
    assert not plan.matches({**attrs, "Интерфейс подключения": ["Fast Ethernet", "RJ45"]}, category_name=PRINTERS)


def test_registered_facets_have_both_proof_and_display_mappings():
    facets = narrative_facets
    keys = facets._NUMERIC.keys() | facets._CHOICES.keys() | facets._SPECIAL_LABELS.keys()
    assert keys == facets._FIELDS.keys() == facets._DISPLAY_FIELDS.keys()
    assert all(set(scoped) <= keys for scoped in facets._TYPE_FACETS.values())
