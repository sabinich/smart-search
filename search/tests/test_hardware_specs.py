import os
from dataclasses import FrozenInstanceError

import pytest

from searchapp.hardware_specs import SPEC_ELIGIBILITY, parse_specs


@pytest.mark.parametrize(("query", "args", "lexical"), [
    ("ноутбук 15,6 дюйма, 16 ГБ ОЗУ и SSD 1 ТБ", ["screen_in:eq:15.6", "ram_gb:eq:16", "ssd_gb:eq:1000"], "ноутбук"),
    ("рабочая станция RAM от 16 GB, HDD не менее 2 ТБ", ["ram_gb:ge:16", "hdd_gb:ge:2000"], "рабочая станция"),
    ("монитор от 24 до 27 дюймов с 2 портами HDMI", ["screen_in:between:24,27", "ports_hdmi:eq:2"], "монитор"),
    ("ИБП 1,5 кВА / не менее 900 Вт", ["ups_va:eq:1500", "ups_w:ge:900"], "ибп"),
    ("блок питания не более 1 200 Вт", ["psu_w:le:1200"], "блок питания"),
    ("коммутатор 24 порта с PoE+", ["switch_ports:eq:24", "poe:has:at"], "коммутатор"),
    ("коммутатор без PoE", ["poe:lacks:any"], "коммутатор"),
    ("ноутбук без HDD", ["hdd_gb:lacks:any"], "ноутбук"),
    ("роутер WI-FI 6E", ["wifi:has:6e"], "роутер"),
    ("Наушники с USB 2.0 Type-A.", ["interface_standard:has:usb 2.0 type-a"], "наушники"),
    ("Маршрутизатор, поддержка 802.11ac.", ["wifi:has:ac"], "маршрутизатор, поддержка"),
    ("Внутренний SSD с SATA III.", ["storage_interface:has:sata3"], "внутренний ssd"),
    ("Внутренний SSD с PCI Express.", ["storage_interface:has:pcie"], "внутренний ssd"),
    ("ноутбук 16 GB RAM 512 GB SSD", ["ram_gb:eq:16", "ssd_gb:eq:512"], "ноутбук"),
    ("ноутбук RAM 16 GB SSD 512 GB", ["ram_gb:eq:16", "ssd_gb:eq:512"], "ноутбук"),
    ("монитор диагональ 27 дюймов", ["screen_in:eq:27"], "монитор"),
    ("материнская плата ASUS на сокете AM5", ["motherboard_socket:has:am5"], "материнская плата asus"),
    ("материнские платы АМ4", ["motherboard_socket:has:am4"], "материнские платы"),
    ("motherboard Socket LGA-1700", ["motherboard_socket:has:lga1700"], "motherboard"),
    ("материнская плата, сокет:AM5", ["motherboard_socket:has:am5"], "материнская плата"),
    ("матплата socket SP5", ["motherboard_socket:has:sp5"], "матплата"),
    ("ИБП с входом IEC 60320 C14 и выходом C13", ["ups_input_plug:has:c14", "ups_output_plug:has:c13"], "ибп"),
    ("стоечный сервер не более 2U", ["rack_height_u:le:2"], "стоечный сервер"),
    ("rack-сервер 2 юнита", ["rack_height_u:eq:2"], "rack-сервер"),
    ("rack-сервер высотой 2U", ["rack_height_u:eq:2"], "rack-сервер"),
])
def test_specs_and_lexical_are_separate(query, args, lexical):
    parsed = parse_specs(query)
    assert parsed.sql_args == {"hardware_specs": args}
    assert parsed.lexical == lexical


@pytest.mark.parametrize("query", [
    "стойка 19 дюймов", "монитор HDMI 2.1", "батарея 12 В 100 Ач", "ноутбук 16 ГБ", "коммутатор 120 Вт",
    "роутер PPPoE", "DATA-SSD-512GB-2", "без SSD 256 ГБ", "SSD 512 ГБ или SSD 1 ТБ", "кроме 24 портов",
    "ноутбук 16 ГБ SSD 512 ГБ", "ноутбук SSD 512 ГБ RAM", "входная мощность ИБП 1500 ВА",
    "кулер для материнской платы AM5", "cooler for motherboard AM5", "процессор Socket AM5",
    "материнская плата без сокета AM5", "материнская плата без AM5", "материнская плата AM4/AM5",
    "материнская плата LGA 1700/1851", "материнская плата ASUS-AM5-D4", "материнская плата AM5Pro",
    "ИБП IEC 60320 C14", "кабель питания с входом C14", "ИБП вход C14/C20", "кабель для ИБП с входом C14",
    "серверная стойка 42U", "направляющие для стоечного сервера 2U", "rack-сервер 2U / 4U",
])
def test_untyped_or_ambiguous_values_are_preserved(query):
    parsed = parse_specs(query)
    assert not parsed.constraints
    assert parsed.lexical == query.casefold()


def test_parsed_result_and_requirements_are_immutable():
    parsed = parse_specs("ноутбук 16 ГБ RAM")
    with pytest.raises(FrozenInstanceError):
        parsed.lexical = "changed"
    parsed.sql_args["hardware_specs"].clear()
    assert parsed.sql_args["hardware_specs"] == ["ram_gb:eq:16"]


@pytest.fixture(scope="module")
def pg():
    dsn = os.environ.get("GRAPH_TEST_DSN")
    if not dsn:
        pytest.skip("GRAPH_TEST_DSN enables the PostgreSQL predicate tests")
    import psycopg
    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        yield conn


def eligible(pg, query, attrs, *, kind="hardware", category="", title="", description="", index_description=None):
    from psycopg.types.json import Jsonb
    row = pg.execute(f"""
        SELECT {SPEC_ELIGIBILITY} AS eligible
        FROM (VALUES (%(kind)s::text, %(category)s::text, %(attrs)s::jsonb,
                      %(title)s::text, %(description)s::text, %(status)s::text, %(index)s::text))
             AS o(kind,category_id,attributes,title_norm,description,quality_status,index_description)
    """, {**parse_specs(query).sql_args, "kind": kind, "category": category, "attrs": Jsonb(attrs),
          "title": title, "description": description, "index": index_description,
          "status": "declared" if index_description is not None else None}).fetchone()
    return row[0]


def test_sql_requires_all_specs_on_one_hardware_offer(pg):
    query = "ноутбук 15,6 дюйма с RAM 16 GB и SSD 1 ТБ"
    attrs = {"Диагональ экрана": ["15,6"], "Объем установленной ОЗУ": ["16 ГБ"], "Объем установленного SSD": ["1 ТБ"]}
    assert eligible(pg, query, attrs)
    assert not eligible(pg, query, attrs, kind="software")
    assert eligible(pg, "обычный запрос", {}, kind="software")
    assert not eligible(pg, query, attrs | {"Объем установленного SSD": ["512 ГБ"], "Емкость аккумулятора": ["1000"]})
    assert not eligible(pg, query, attrs | {"Объем установленной ОЗУ": [], "Макс. объем памяти": ["16"]})


def test_sql_uses_declared_power_units_connector_and_absence_fields(pg):
    ups = {"Выходная мощность": ["1500"], "Эффективная мощность": ["900"]}
    assert eligible(pg, "ИБП 1500 ВА / 900 Вт", ups, category="82080")
    assert not eligible(pg, "ИБП 1500 Вт", ups, category="82080")
    assert not eligible(pg, "ИБП 1500 ВА", ups, category="137938")
    assert not eligible(pg, "монитор с 2 HDMI", {"Интерфейсы": ["HDMI", "HDMI mini"]})
    assert eligible(pg, "монитор с 2 HDMI", {"Разъемы HDMI": ["2"]})
    assert eligible(pg, "ноутбук без HDD", {"Объем установленного HDD": ["не установлен"]})
    assert not eligible(pg, "ноутбук без HDD", {})
    assert not eligible(pg, "ноутбук без HDD", {"Объем установленного HDD": ["не установлен", "1 ТБ"]})
    assert not eligible(pg, "HDD 2 ТБ", {"Ёмкость диска": ["2000"]}, category="78997", title="накопитель adata ssd")
    assert eligible(pg, "HDD 2 ТБ", {"Ёмкость диска": ["2000"]}, category="78997", title="жесткий диск toshiba")
    assert not eligible(pg, "диск 2 ТБ", {"Емкость накопителя": ["1 ТБ + 1 ТБ"]})


def test_sql_requires_declared_network_support_and_explicit_switch_counts(pg):
    poe = {"ПредоставлениеPoE": ["PoE Plus (IEEE 802.3at)"]}
    assert eligible(pg, "коммутатор 24 порта PoE+", poe, category="85741", title="24-портовый коммутатор")
    assert not eligible(pg, "коммутатор 24 порта PoE+", poe, category="85741", title="коммутатор model-24p-poe")
    assert not eligible(pg, "коммутатор 24 порта PoE+", poe, category="85741", description="Матрица · 24 × 10/100 port")
    assert not eligible(pg, "коммутатор от 24 портов PoE+", poe, category="85741",
                        description="Матрица · 24 × 10/100 port", index_description="")
    assert eligible(pg, "коммутатор от 24 портов PoE+", poe, category="85741", description="Матрица · 2 × Gigabit port, 24 × 10/100 port, черный")
    assert not eligible(pg, "коммутатор 24 порта", {}, category="85741", title="коммутатор совместимый с 24 портами")
    assert not eligible(pg, "коммутатор PoE", {"ПредоставлениеPoE": ["Passive PoE"]})
    assert eligible(pg, "коммутатор без PoE", {"ПредоставлениеPoE": ["Нет"]})
    assert not eligible(pg, "коммутатор без PoE", {}, title="коммутатор без poe")
    assert eligible(pg, "роутер Wi-Fi 5", {"Протоколы Wi-Fi": ["802.11ac"]})
    assert not eligible(pg, "роутер Wi-Fi 6E", {"Протоколы Wi-Fi": ["802.11ax"]})
    assert not eligible(pg, "роутер Wi-Fi 6", {}, title="совместим с wi-fi 6 устройствами")


def test_memory_and_interface_require_the_exact_declared_standard(pg):
    assert eligible(pg, "нужны модули памяти DDR5", {"Тип памяти": ["DDR5"]})
    assert not eligible(pg, "нужны модули памяти DDR5", {"Тип памяти": ["DDR4"]}, title="плата также поддерживает ddr5")
    usb = "гарнитура с интерфейсом USB 3.0 Type-C"
    assert eligible(pg, usb, {"Интерфейс подключения": ["USB 3.0 Type-C"]})
    assert not eligible(pg, usb, {"Интерфейс подключения": ["USB 2.0 Type-C", "USB 3.0 Type-A"]})
    assert eligible(pg, "SSD SATA III.", {"Интерфейс": ["SATA3"]})
    assert not eligible(pg, "SSD SATA III.", {"Интерфейс": ["SATA2"]})
    assert eligible(pg, "SSD PCI Express.", {"Интерфейс": ["PCI Express"]})
    assert not eligible(pg, "SSD PCI Express.", {"Интерфейс": ["SATA3"]})
    assert not eligible(pg, "SSD PCI Express.", {"Интерфейс": ["M.2"]})
    assert eligible(pg, "роутер 802.11ac.", {"Протоколы Wi-Fi": ["Wi-Fi 802.11ac"]})
    assert not eligible(pg, "роутер 802.11ac.", {"Протоколы Wi-Fi": ["802.11ad"]})


def test_specs_follow_the_requested_device_across_requirements_sentences():
    from searchapp.hardware_specs import parse_requested_specs

    parsed = parse_requested_specs("Коммутатор на 24 порта уже стоит. Нужен SSD. Разрешен только SATA III.")
    assert parsed.sql_args == {"hardware_specs": ["storage_interface:has:sata3"]}


def test_requested_motherboard_socket_can_be_in_a_separate_requirement():
    from searchapp.hardware_specs import parse_requested_specs

    parsed = parse_requested_specs("Нужна материнская плата. Обязательно сокет AM5.")
    assert parsed.sql_args == {"hardware_specs": ["motherboard_socket:has:am5"]}
    assert parsed.lexical == "материнская плата"


def test_sql_motherboard_socket_is_exact_scoped_and_structured(pg):
    query = "материнская плата LGA 1700"
    assert eligible(pg, query, {"Сокет": ["LGA 1700"]}, category="75936")
    assert eligible(pg, "материнская плата AM5", {"Сокет": ["Socket AM5"]}, category="75936")
    assert not eligible(pg, query, {"Сокет": ["LGA 1851"]}, category="75936")
    assert not eligible(pg, query, {"Сокет": ["LGA 1700 ready"]}, category="75936")
    assert not eligible(pg, query, {"Сокет": ["LGA 1700"]}, category="74232")
    assert not eligible(pg, query, {"Совместимый сокет": ["LGA 1700"]}, category="75936", title="плата lga 1700")


def test_sql_ups_plug_direction_and_rack_height_require_separate_evidence(pg):
    query = "ИБП вход C14 и выход C13"
    assert eligible(pg, query, {"Вход питания": ["IEC 60320 C14"], "Выходной разъем": ["IEC 60320 C13"]}, category="82080")
    assert not eligible(pg, query, {"Вход питания": ["IEC 60320 C13"], "Выходной разъем": ["IEC 60320 C14"]}, category="82080")
    assert not eligible(pg, "ИБП вход C14", {"Выходной разъем": ["IEC 60320 C14"]}, category="82080")
    assert eligible(pg, "rack-сервер до 2U", {"Высота Rackmount": ["2U"]}, category="86563")
    assert not eligible(pg, "rack-сервер до 2U", {"Высота Rackmount": ["4U"]}, category="86563")
    assert not eligible(pg, "rack-сервер 2U", {"Высота Rackmount": ["2"]}, category="86563", title="сервер 2u")
    assert not eligible(pg, "rack-сервер 2U", {"Высота Rackmount": ["2U"]}, category="87317")


def test_display_resolution_and_rate_are_independent_offer_requirements():
    parsed = parse_specs("монитор 4K 144 Гц")
    assert parsed.lexical == "монитор"
    assert parsed.sql_args == {"hardware_specs": ["native_resolution:has:3840x2160", "refresh_hz:eq:144"]}
    assert parse_specs("монитор 2560 × 1440 от 120 Hz").sql_args == {
        "hardware_specs": ["native_resolution:has:2560x1440", "refresh_hz:ge:120"],
    }
    assert not parse_specs("кабель для монитора 4K 144 Гц").constraints


def test_sql_checks_native_screen_resolution_and_declared_refresh_rate(pg):
    request = "монитор 4k 144 Гц"
    attrs = {"Разрешение экрана": ["3840 x 2160"], "Частота обновления": ["144 Гц"]}
    assert eligible(pg, request, attrs)
    assert not eligible(pg, request, attrs, kind="software")
    assert not eligible(pg, request, attrs | {"Разрешение экрана": ["FullHD"]})
    assert not eligible(pg, request, {"Разрешение экрана": ["4K"]}, title="monitor 144 hz")
